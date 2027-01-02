use rusqlite::Connection;
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use tempfile::{tempdir, TempDir};

const FACT: &[&str] = &["inspect-fact", "session.TTL_SECONDS"];

struct Fixture {
    _temp: TempDir,
    root: PathBuf,
    db: PathBuf,
}

impl Fixture {
    fn new() -> Self {
        let temp = tempdir().unwrap();
        let root = temp.path().join("src");
        fs::create_dir(&root).unwrap();
        let db = temp.path().join("knowledge.sqlite");
        for name in ["settings", "session", "rates", "billing"] {
            let file = format!("{name}.py");
            let path = Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../fixtures/m1")
                .join(&file);
            fs::copy(path, root.join(file)).unwrap();
        }
        Self {
            _temp: temp,
            root,
            db,
        }
    }
    fn write(&self, module: &str, source: &str) {
        fs::write(self.root.join(format!("{module}.py")), source).unwrap();
    }
    fn delete(&self, module: &str) {
        fs::remove_file(self.root.join(format!("{module}.py"))).unwrap();
    }
    fn connection(&self) -> Connection {
        Connection::open(&self.db).unwrap()
    }
    fn cmd(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive"));
        cmd.arg("--root").arg(&self.root).arg("--db").arg(&self.db);
        cmd
    }
    fn run(&self, args: &[&str], fresh: bool) -> (Value, Value) {
        let mut cmd = self.cmd();
        if fresh {
            cmd.arg("--fresh");
        }
        let out = cmd.arg("--stats").args(args).output().unwrap();
        let parse = |bytes: &[u8]| {
            serde_json::from_slice::<Value>(bytes)
                .unwrap_or_else(|_| panic!("invalid CLI output {out:?}"))
        };
        let answer = parse(&out.stdout);
        let stats = parse(&out.stderr);
        assert_eq!(
            out.status.success(),
            matches!(answer["status"].as_str(), Some("verified" | "source")),
            "{answer}"
        );
        if !out.status.success() {
            assert!(answer.get("value").is_none());
        }
        (answer, stats)
    }
    fn warm(&self) -> (Value, Value) {
        self.run(FACT, false)
    }
    fn compare(&self, expected: Option<i64>) -> (Value, Value) {
        let (answer, stats) = self.warm();
        assert_eq!(answer, self.run(FACT, true).0);
        assert_eq!(answer["value"].as_i64(), expected, "{answer}");
        assert_eq!(
            answer["status"],
            if expected.is_some() {
                "verified"
            } else {
                "unknown"
            }
        );
        (answer, stats)
    }
    fn seed(&self) {
        let (answer, stats) = self.warm();
        assert_eq!(answer["value"], 1800, "{answer}");
        assert_eq!(stats["parses"], 4);
        assert_eq!(stats["arithmetic"], 1);
    }
}

#[test]
fn independent_edits_refresh_evidence_and_cut_off_arithmetic() {
    for (name, text, value, parses, reused, arithmetic, line) in [
        ("restart", None, 1800, 0, 3, 0, 1),
        (
            "theme",
            Some("MINUTES = 30\nTHEME = 'light'\n"),
            1800,
            1,
            3,
            0,
            1,
        ),
        (
            "comment",
            Some("# moved\nMINUTES = 30\nTHEME = \"dark\"\n"),
            1800,
            1,
            3,
            0,
            2,
        ),
        (
            "value",
            Some("MINUTES = 45\nTHEME = \"dark\"\n"),
            2700,
            1,
            0,
            1,
            1,
        ),
        (
            "equivalent",
            Some("MINUTES = 15 + 15\nTHEME = \"dark\"\n"),
            1800,
            1,
            2,
            1,
            1,
        ),
    ] {
        let f = Fixture::new();
        f.seed();
        if let Some(text) = text {
            f.write("settings", text);
        }
        let (answer, stats) = f.compare(Some(value));
        println!("{name} -> {value} {stats}");
        assert_eq!(stats["files_read"], 8);
        assert_eq!(stats["parses"], parses);
        assert_eq!(stats["reused_facts"], reused);
        assert_eq!(stats["arithmetic"], arithmetic);
        assert_eq!(answer["evidence"][0]["line"], line);
        if let Some(text) = text {
            assert_eq!(
                answer["evidence"][0]["digest"],
                blake3::hash(text.as_bytes()).to_hex().as_str()
            );
        }
    }
}

#[test]
fn import_replacement_deletion_and_revert() {
    let f = Fixture::new();
    let (original, _) = f.warm();
    let initial = fs::read_to_string(f.root.join("session.py")).unwrap();
    f.write("alternate", "MINUTES = 30\n");
    f.write(
        "session",
        "from alternate import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    );
    let (answer, stats) = f.compare(Some(1800));
    assert_eq!(stats["arithmetic"], 0);
    assert_eq!(answer["evidence"][0]["relative_path"], "alternate.py");
    let input: String = f
        .connection()
        .query_row(
            "SELECT input FROM edges WHERE consumer='session.MINUTES'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(input, "alternate.MINUTES");
    f.delete("alternate");
    f.compare(None);
    let live: i64 = f
        .connection()
        .query_row(
            "SELECT COUNT(*) FROM facts WHERE dirty=0 AND symbol='session.TTL_SECONDS'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(live, 0);
    f.write("session", &initial);
    assert_eq!(f.compare(Some(1800)).0, original);
}

#[test]
fn ordered_inputs_and_unqueried_dependents() {
    let f = Fixture::new();
    f.write("settings", "A = 3\nB = 4\nMINUTES = A * 10 + B\n");
    f.write("other", "from settings import MINUTES\nX = MINUTES * 2\n");
    f.compare(Some(2040));
    let other = &["inspect-fact", "other.X"];
    assert_eq!(f.run(other, false).0["value"], 68);
    f.write("settings", "A = 4\nB = 3\nMINUTES = A * 10 + B\n");
    f.compare(Some(2580));
    let dirty: i64 = f
        .connection()
        .query_row("SELECT dirty FROM facts WHERE symbol='other.X'", [], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(dirty, 1);
    assert_eq!(f.run(other, false).0["value"], 86);
    f.write("settings", "A = 4\nB = 3\nMINUTES = A * 10 * B\n");
    f.compare(Some(7200));
}

#[test]
fn cache_partition_and_reset() {
    let f = Fixture::new();
    let git = f.root.join(".git");
    fs::create_dir(&git).unwrap();
    fs::write(git.join("HEAD"), "ref: refs/heads/main\n").unwrap();
    f.seed();
    fs::write(git.join("HEAD"), "ref: refs/heads/next\n").unwrap();
    f.seed();
    f.connection()
        .execute("UPDATE scopes SET verifier='older-verifier'", [])
        .unwrap();
    f.seed();
    let mut other = Fixture::new();
    other.db = f.db.clone();
    other.seed();
    assert!(f.cmd().arg("cache-reset").status().unwrap().success());
    f.seed();
    assert_eq!(other.warm().1["parses"], 0);
    let inside = f.root.join("inside.sqlite");
    let out = Command::new(env!("CARGO_BIN_EXE_kive"))
        .arg("--root")
        .arg(&f.root)
        .arg("--db")
        .arg(&inside)
        .args(FACT)
        .output()
        .unwrap();
    assert!(!out.status.success() && !inside.exists());
}

#[test]
fn source_index_reuse_missed_events_and_new_conflicts() {
    let f = Fixture::new();
    f.seed();
    let args = &["find-source", "payment", "--depth", "1"];
    let (first, stats) = f.run(args, false);
    assert_eq!(first["status"], "source");
    assert_eq!(stats["parses"], 0);
    f.write("rates", "def discount(amount):\n    return 0\n");
    let (second, stats) = f.run(args, false);
    assert_eq!(stats["parses"], 1);
    assert_ne!(first, second);
    assert_eq!(second, f.run(args, true).0);
    let path = f.root.join("settings.py");
    let old = fs::metadata(&path).unwrap().modified().unwrap();
    let src = fs::read_to_string(&path).unwrap();
    f.write("settings", &src.replace("30", "45"));
    fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_modified(old)
        .unwrap();
    f.compare(Some(2700));
    fs::create_dir(f.root.join("settings")).unwrap();
    f.compare(None);
    fs::remove_dir(f.root.join("settings")).unwrap();
    fs::write(f.root.join(".gitignore"), "settings.py\n").unwrap();
    f.compare(None);
}

#[test]
fn rollback_on_interrupted_publish_and_corrupt_cache() {
    let f = Fixture::new();
    f.seed();
    f.write("settings", "MINUTES = 45\n");
    let conn = f.connection();
    conn.execute_batch("CREATE TRIGGER interrupt BEFORE INSERT ON edges BEGIN SELECT RAISE(ABORT,'interrupted'); END;").unwrap();
    let (err, _) = f.warm();
    assert_eq!(err["status"], "unknown");
    assert!(
        err["reason"].as_str().unwrap().contains("interrupted"),
        "{err}"
    );
    let value: String = conn
        .query_row(
            "SELECT value FROM facts WHERE symbol='session.TTL_SECONDS'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(value, r#"{"k":"i","v":1800}"#);
    conn.execute_batch("DROP TRIGGER interrupt").unwrap();
    f.compare(Some(2700));
    conn.execute(
        "UPDATE facts SET value=999 WHERE symbol='session.TTL_SECONDS'",
        [],
    )
    .unwrap();
    assert_eq!(f.warm().0["status"], "unknown");
    drop(conn);
    fs::write(&f.db, b"broken sqlite cache").unwrap();
    assert_eq!(f.warm().0["status"], "unknown");
    assert_eq!(f.run(FACT, true).0["value"], 2700);
}

#[test]
fn process_exit_leaves_no_partial_publication() {
    if let Some(path) = std::env::var_os("M2_TEST_CRASH_CACHE") {
        let conn = Connection::open(path).unwrap();
        conn.execute_batch(
            "BEGIN IMMEDIATE;
             DELETE FROM edges;
             UPDATE facts SET value = -1;
             DELETE FROM files;",
        )
        .unwrap();
        // Exit without running SQLite or Rust destructors.
        std::process::exit(71);
    }
    let f = Fixture::new();
    f.seed();
    let status = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "process_exit_leaves_no_partial_publication"])
        .env("M2_TEST_CRASH_CACHE", &f.db)
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(71));
    let (answer, stats) = f.compare(Some(1800));
    assert_eq!(answer["evidence"].as_array().unwrap().len(), 3);
    assert_eq!(stats["parses"], 0);
    assert_eq!(stats["reused_facts"], 3);
    let edges: i64 = f
        .connection()
        .query_row("SELECT COUNT(*) FROM edges", [], |r| r.get(0))
        .unwrap();
    assert_eq!(edges, 2);
}

#[test]
fn syntax_failure_and_corrupt_analysis_never_return_prior_values() {
    let f = Fixture::new();
    f.seed();
    f.write("settings", "MINUTES = (");
    f.compare(None);
    f.write("settings", "MINUTES = 12");
    f.compare(Some(720));
    f.connection()
        .execute(
            "UPDATE files SET analysis=x'00' WHERE module='settings'",
            [],
        )
        .unwrap();
    let (err, _) = f.warm();
    assert_eq!(err["status"], "unknown");
    assert_eq!(err["reason"], "corrupt cached analysis");
    assert!(f.cmd().arg("cache-reset").status().unwrap().success());
    f.compare(Some(720));
}

#[test]
fn simultaneous_writers_serialize_refresh() {
    let f = Fixture::new();
    f.seed();
    f.write("settings", "MINUTES = 45\n");
    let children: Vec<_> = (0..3)
        .map(|_| {
            f.cmd()
                .args(FACT)
                .stdout(std::process::Stdio::piped())
                .spawn()
                .unwrap()
        })
        .collect();
    for child in children {
        let out = child.wait_with_output().unwrap();
        let answer: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(answer["value"], 2700, "{answer}");
    }
    assert_eq!(f.compare(Some(2700)).1["parses"], 0);
}

// Construct the expected proof from fixture lines without using the engine's
// parser, binding resolver, offset calculations or evaluation code.
fn evidence(module: &str, source: &str, line: usize, name: &str, role: &str) -> Value {
    let statement = source.lines().nth(line - 1).unwrap();
    let start = source.find(statement).unwrap();
    json!({"symbol":format!("{module}.{name}"),"relative_path":format!("{module}.py"),
        "role":role,"line":line,"end_line":line,"source":statement,
        "start_byte":start,"end_byte":start+statement.len(),
        "digest":blake3::hash(source.as_bytes()).to_hex().as_str()})
}

#[test]
fn seeded_mixed_edits() {
    const SEED: u64 = 0x51ec71;
    let mut state = SEED;
    let mut draw = |limit: u64| {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (state >> 32) % limit
    };
    let f = Fixture::new();
    f.seed();
    let mut totals = [[0u64; 5]; 2];
    let mut verified = 0;
    let mut minutes = 30;
    let mut module = "settings";
    let mut factor = 60;
    for round in 0..10 {
        let mut edits = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];
        for i in (1..edits.len()).rev() {
            edits.swap(i, draw(i as u64 + 1) as usize);
        }
        for (index, edit) in edits.into_iter().enumerate() {
            let step = round * 10 + index + 1;
            if edit == 0 {
                minutes = 10 + draw(80);
            }
            if edit == 1 {
                factor = 1 + draw(120);
            }
            if edit == 2 {
                module = if module == "settings" {
                    "defaults"
                } else {
                    "settings"
                };
            }
            let declaration = match edit {
                3 => format!("MINUTES = {} + 1", minutes - 1),
                4 => "MINUTES = getenv('LIMIT')".into(),
                5 => "from session import TTL_SECONDS\nMINUTES = TTL_SECONDS".into(),
                6 => "MINUTES = 15\nMINUTES = 30".into(),
                _ => format!("MINUTES = {minutes}"),
            };
            let prefix = if edit == 7 {
                format!("# café {step}\r\n")
            } else {
                String::new()
            };
            let settings = format!("{prefix}{declaration}\nTHEME = 'theme{step}'\n");
            let session =
                format!("from {module} import MINUTES\nTTL_SECONDS = MINUTES * {factor}\n");
            f.write("session", &session);
            f.write(module, &settings);
            if edit == 8 {
                f.delete(module);
            }
            let (warm, wstats) = f.warm();
            let (fresh, fstats) = f.run(FACT, true);
            assert_eq!(warm, fresh, "seed {SEED} step {step} edit {edit}");
            if matches!(edit, 4 | 5 | 6 | 8) {
                assert_eq!(warm["status"], "unknown", "step {step}: {warm}");
                assert!(warm.get("value").is_none() && warm.get("evidence").is_none());
            } else {
                verified += 1;
                let expected = json!({
                    "status":"verified","scope":"static_integer_expression",
                    "symbol":"session.TTL_SECONDS","value":minutes*factor,
                    "evidence":[
                        evidence(module,&settings,if edit==7{2}else{1},"MINUTES","assignment"),
                        evidence("session",&session,1,"MINUTES","import"),
                        evidence("session",&session,2,"TTL_SECONDS","assignment")
                    ]
                });
                assert_eq!(warm, expected, "seed {SEED} step {step} edit {edit}");
            }
            for (counts, stats) in totals.iter_mut().zip([wstats, fstats]) {
                for (n, key) in [
                    "files_read",
                    "parses",
                    "reused_facts",
                    "evaluated_facts",
                    "arithmetic",
                ]
                .iter()
                .enumerate()
                {
                    counts[n] += stats[key].as_u64().unwrap();
                }
            }
        }
    }
    assert_eq!(verified, 60);
    println!("seed={SEED}, 100 edits, {verified} verified, 40 unknown; reads, parses, reused, evaluated, arithmetic: warm={:?}, fresh={:?}",totals[0],totals[1]);
}
