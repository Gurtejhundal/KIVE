use serde_json::{json, Value};
use std::fs;
use std::path::Path;
use std::process::{Command, Output};
use tempfile::{tempdir, TempDir};

const FACT: &[&str] = &["inspect-fact", "session.TTL_SECONDS"];

fn fixtures() -> TempDir {
    let root = tempdir().unwrap();
    for file in ["billing.py", "rates.py", "settings.py", "session.py"] {
        let source = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../fixtures/m1")
            .join(file);
        fs::copy(source, root.path().join(file)).unwrap();
    }
    root
}

fn invoke(root: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_kive"))
        .current_dir(root)
        .arg("--root")
        .arg(root)
        .args(args)
        .output()
        .unwrap()
}

fn check(root: &Path, args: &[&str], expected: &str) -> Value {
    let output = invoke(root, args);
    let body: Value = serde_json::from_slice(&output.stdout)
        .unwrap_or_else(|_| panic!("invalid response: {output:?}"));
    assert_eq!(body["status"], expected, "{body}");
    assert_eq!(
        output.status.success(),
        matches!(expected, "verified" | "source")
    );
    if expected == "unknown" || expected == "ambiguous" {
        assert!(body.get("value").is_none());
    }
    body
}

fn unknown(root: &Path, args: &[&str], reason: &str) {
    let body = check(root, args, "unknown");
    assert!(body["reason"].as_str().unwrap().contains(reason), "{body}");
}

fn exact(root: &Path, entry: &Value) {
    let bytes = fs::read(root.join(entry["relative_path"].as_str().unwrap())).unwrap();
    let start = entry["start_byte"].as_u64().unwrap() as usize;
    let end = entry["end_byte"].as_u64().unwrap() as usize;
    assert_eq!(
        entry["source"].as_str().unwrap().as_bytes(),
        &bytes[start..end]
    );
    assert_eq!(entry["digest"], blake3::hash(&bytes).to_hex().as_str());
    let line = |pos| 1 + bytes[..pos].iter().filter(|&&b| b == b'\n').count();
    assert_eq!(entry["line"], line(start));
    assert_eq!(entry["end_line"], line(end));
}

#[test]
fn payment_depth_and_exact_source() {
    let root = fixtures();
    for depth in ["0", "1"] {
        let body = check(
            root.path(),
            &["find-source", "payment", "--depth", depth],
            "source",
        );
        let items = body["excerpts"].as_array().unwrap();
        assert_eq!(items[0]["symbol"], "billing.calculate_payment");
        assert!(!body.to_string().contains("report"));
        if depth == "0" {
            assert_eq!(items.len(), 1);
            assert_eq!(body["omitted"], json!(["rates.discount: depth limit"]));
        } else {
            assert_eq!(items.len(), 2);
            assert_eq!(items[1]["symbol"], "rates.discount");
            assert_eq!(items[1]["role"], "call_hint");
            assert_eq!(body["omitted"], json!([]));
        }
        for item in items {
            exact(root.path(), item);
        }
    }
}

#[test]
fn timeout_has_complete_current_evidence() {
    let root = fixtures();
    let body = check(root.path(), FACT, "verified");
    assert_eq!(body["scope"], "static_integer_expression");
    assert_eq!(body["value"], 1800);
    let proof = body["evidence"].as_array().unwrap();
    assert_eq!(proof.len(), 3);
    assert_eq!(proof[0]["source"], "MINUTES = 30");
    assert_eq!(proof[1]["source"], "from settings import MINUTES");
    assert_eq!(proof[1]["role"], "import");
    assert_eq!(proof[2]["source"], "TTL_SECONDS = MINUTES * 60");
    for item in proof {
        exact(root.path(), item);
    }
    fs::write(
        root.path().join("settings.py"),
        "# café\r\nMINUTES = 45\r\n",
    )
    .unwrap();
    let changed = check(root.path(), FACT, "verified");
    assert_eq!(changed["value"], 2700);
    assert_eq!(changed["evidence"][0]["line"], 2);
    exact(root.path(), &changed["evidence"][0]);
}

#[test]
fn hours_walkthrough() {
    let root = tempdir().unwrap();
    fs::write(
        root.path().join("session.py"),
        "from settings import HOURS\nTTL = HOURS * 3600\n",
    )
    .unwrap();
    let args = &["inspect-fact", "session.TTL"];
    for (input, expected) in [
        ("HOURS = 24", 86400),
        ("# moved\nHOURS = 24", 86400),
        ("HOURS = 12", 43200),
        ("HOURS = 12 + 12", 86400),
    ] {
        fs::write(root.path().join("settings.py"), input).unwrap();
        let body = check(root.path(), args, "verified");
        assert_eq!(body["value"], expected);
        exact(root.path(), &body["evidence"][0]);
    }
    for input in ["", "HOURS = getenv('HOURS')"] {
        fs::write(root.path().join("settings.py"), input).unwrap();
        check(root.path(), args, "unknown");
    }
}

#[test]
fn earlier_bindings_import_alias_and_precedence() {
    let root = fixtures();
    fs::write(
        root.path().join("settings.py"),
        "A = 2\nB = A * (A + 3)\nMINUTES = B + 2 * B\n",
    )
    .unwrap();
    fs::write(
        root.path().join("session.py"),
        "from settings import MINUTES as M\nTTL_SECONDS = M * 60\n",
    )
    .unwrap();
    let body = check(root.path(), FACT, "verified");
    assert_eq!(body["value"], 1800);
    assert_eq!(body["evidence"].as_array().unwrap().len(), 5);
}

#[test]
fn rejects_invalid_unsupported_and_ambiguous_bindings() {
    let root = fixtures();
    for (input, reason) in [
        ("MINUTES = (", "invalid syntax"),
        ("MINUTES = True", "booleans do not coerce"),
        ("MINUTES = '30'", "requires integers"),
        ("MINUTES = 60 / 2", "unsupported"),
        ("MINUTES = call()", "unsupported"),
        ("MINUTES = 30\nOTHER = (MINUTES := 45)", "unsupported"),
        ("MINUTES = 30\nOTHER = 1 + mutate()", "unsupported"),
        ("MINUTES = 30\nOTHER = f'{mutate()}'", "unsupported"),
        ("MINUTES = X\nX = 30", "forward"),
        ("MINUTES = 30\nMINUTES = 45", "ambiguous"),
        ("if flag:\n    MINUTES = 30", "unsupported"),
        ("from other import *\nMINUTES = 30", "unsupported"),
        ("MINUTES = 9223372036854775808", "i64"),
        ("MINUTES = 9223372036854775807 + 1", "overflow"),
        ("MINUTES = 9223372036854775807 * 2", "overflow"),
    ] {
        fs::write(root.path().join("settings.py"), input).unwrap();
        unknown(root.path(), FACT, reason);
    }
}

#[test]
fn missing_module_missing_binding_and_cycle() {
    let root = fixtures();
    let settings = root.path().join("settings.py");
    fs::remove_file(&settings).unwrap();
    unknown(root.path(), FACT, "missing");
    fs::write(&settings, "OTHER = 1").unwrap();
    unknown(root.path(), FACT, "missing binding");
    fs::write(
        &settings,
        "from session import TTL_SECONDS\nMINUTES = TTL_SECONDS",
    )
    .unwrap();
    unknown(root.path(), FACT, "cycle");
    fs::write(&settings, "MINUTES = 30").unwrap();
    fs::create_dir(root.path().join("settings")).unwrap();
    unknown(root.path(), FACT, "ambiguous module");
}

#[test]
fn ranking_lists_competing_candidates() {
    let root = fixtures();
    fs::write(
        root.path().join("extra.py"),
        "def calculate_payment():\n    pass\n",
    )
    .unwrap();
    let body = check(root.path(), &["find-source", "payment"], "ambiguous");
    assert_eq!(
        body["candidates"],
        json!([
            "billing.calculate_payment (line 4)",
            "extra.calculate_payment (line 1)"
        ])
    );
    let body = check(
        root.path(),
        &["find-source", "billing.calculate_payment"],
        "source",
    );
    assert_eq!(body["excerpts"][0]["symbol"], "billing.calculate_payment");
    fs::write(root.path().join("extra.py"), "class payment:\n    pass\n").unwrap();
    let body = check(root.path(), &["find-source", "payment"], "source");
    assert_eq!(body["excerpts"][0]["symbol"], "extra.payment");
}

#[test]
fn budget_includes_proof_and_final_newline() {
    let root = fixtures();
    for args in [FACT, &["find-source", "payment"]] {
        let bytes = invoke(root.path(), args).stdout.len();
        let mut limited = args.to_vec();
        let size = bytes.to_string();
        limited.extend(["--max-bytes", &size]);
        assert!(invoke(root.path(), &limited).status.success());
        let smaller = (bytes - 1).to_string();
        *limited.last_mut().unwrap() = &smaller;
        unknown(root.path(), &limited, "insufficient budget");
        *limited.last_mut().unwrap() = "1";
        let tiny = invoke(root.path(), &limited);
        assert!(!tiny.status.success() && tiny.stdout.is_empty());
    }
}

#[test]
fn bounded_file_depth_and_traversal() {
    let root = fixtures();
    let settings = root.path().join("settings.py");
    unknown(
        root.path(),
        &["find-source", "payment", "--depth", "9"],
        "depth limit",
    );
    fs::write(
        &settings,
        format!("MINUTES = {}1{}", "(".repeat(60), ")".repeat(60)),
    )
    .unwrap();
    unknown(root.path(), FACT, "limit exceeded");
    fs::write(&settings, " ".repeat(256 * 1024 + 1)).unwrap();
    unknown(root.path(), FACT, "file size limit");
    fs::write(&settings, "MINUTES = 30").unwrap();
    for n in 0..125 {
        fs::write(root.path().join(format!("extra{n}.py")), "").unwrap();
    }
    unknown(root.path(), FACT, "traversal limit");
}

#[test]
fn ignores_private_files_and_rejects_path_queries() {
    let root = fixtures();
    fs::write(root.path().join(".gitignore"), "settings.py\n").unwrap();
    fs::write(root.path().join("credentials.py"), "PRIVATE = 42").unwrap();
    fs::write(root.path().join("auth.py"), "API_KEY = 'example'").unwrap();
    unknown(root.path(), FACT, "excluded");
    for name in ["MINUTES", "PRIVATE", "API_KEY"] {
        unknown(root.path(), &["find-source", name], "no matching");
    }
    unknown(
        root.path(),
        &["inspect-fact", "../settings.MINUTES"],
        "invalid query",
    );
}

#[test]
fn never_executes_or_imports_python() {
    let root = fixtures();
    fs::write(
        root.path().join("settings.py"),
        "open('executed', 'w').write('ran')\nMINUTES = 30",
    )
    .unwrap();
    unknown(root.path(), FACT, "unsupported");
    check(root.path(), &["find-source", "settings.MINUTES"], "source");
    assert!(!root.path().join("executed").exists());
    assert_eq!(fs::read_dir(root.path()).unwrap().count(), 4);
}

#[test]
fn rejects_link_escape() {
    let outside = tempdir().unwrap();
    let root = fixtures();
    let link = root.path().join("settings.py");
    let target = outside.path().join("external.py");
    fs::write(&target, "MINUTES = 987654").unwrap();
    fs::remove_file(&link).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(&target, &link).unwrap();
    #[cfg(windows)]
    if let Err(err) = std::os::windows::fs::symlink_file(&target, &link) {
        // Windows without Developer Mode requires a privilege for file symlinks.
        // Exercise the same reparse-point policy with an unprivileged directory junction.
        assert_eq!(err.raw_os_error(), Some(1314));
        let status = Command::new("powershell.exe").args(["-NoProfile", "-NonInteractive", "-Command",
            "New-Item -ItemType Junction -Path $env:M1_LINK -Target $env:M1_OUTSIDE -ErrorAction Stop | Out-Null"])
            .env("M1_LINK", &link).env("M1_OUTSIDE", outside.path()).status().unwrap();
        assert!(status.success());
    }
    unknown(root.path(), FACT, "excluded");
    unknown(root.path(), &["find-source", "MINUTES"], "no matching");
    assert_eq!(fs::read_to_string(target).unwrap(), "MINUTES = 987654");
}
