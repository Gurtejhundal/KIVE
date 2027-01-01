use kive_core::{QueryOptions, Request, Session, Strategy};
use serde_json::{json, Value};
use std::{fs, path::Path, process::Command};
use tempfile::TempDir;

fn fixture() -> TempDir {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("src");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("app.py"), "from cfg import N\nX = N * 3\n").unwrap();
    fs::write(root.join("cfg.py"), "N = 10\n").unwrap();
    tmp
}

fn session(t: &Path, scoped: bool, strategy: Strategy) -> Session {
    Session::new(
        t.join("src"),
        Some(t.join("cache.sqlite")),
        QueryOptions {
            scoped,
            metrics: true,
            ..Default::default()
        },
        false,
        Some(strategy),
    )
    .unwrap()
}

fn call(s: &Session) -> (Value, Value) {
    let (body, stats, meta) = s.query(Request::InspectFact { symbol: "app.X" });
    let stats = json!(stats);
    assert_eq!(stats["execution"]["selected"], meta.mode);
    (json!(body), stats)
}

#[test]
fn legacy_and_explicit_cli_policies() {
    let tmp = fixture();
    let invoke = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_kive"))
            .arg("--root")
            .arg(tmp.path().join("src"))
            .args(args)
            .args(["--stats", "inspect-fact", "app.X"])
            .output()
            .unwrap()
    };
    for args in [
        vec!["--strategy", "persistent"],
        vec!["--fresh", "--strategy", "auto"],
        vec!["--strategy", "adaptive"],
        vec!["--fresh", "--strategy", "persistent", "--db", "unused"],
    ] {
        assert!(!invoke(&args).status.success());
    }
    let a = invoke(&["--fresh"]);
    let b = invoke(&["--strategy", "auto"]);
    let c = invoke(&["--strategy", "fresh"]);
    assert!(a.status.success() && b.status.success() && c.status.success());
    assert_eq!(a.stdout, b.stdout);
    assert_eq!(a.stdout, c.stdout);
    let stats = |bytes: &[u8]| serde_json::from_slice::<Value>(bytes).unwrap();
    assert!(stats(&a.stderr).get("execution").is_none());
    assert_eq!(stats(&b.stderr)["execution"]["fallback"], "no_database");
}

#[test]
fn scope_is_invariant_and_search_always_full() {
    let tmp = fixture();
    let t = tmp.path();
    fs::write(t.join("src/other.py"), "BAD = (").unwrap();
    for mode in [Strategy::Fresh, Strategy::Persistent, Strategy::Auto] {
        let full = session(t, false, mode);
        let scoped = session(t, true, mode);
        let (answer, s) = call(&full);
        assert_eq!(answer["status"], "unknown");
        assert_eq!(s["execution"]["scope"], "full");
        assert_eq!(call(&scoped).0["value"], 30);
        let (answer, stats, _) = scoped.query(Request::FindSource {
            query: "X",
            depth: 0,
        });
        assert_eq!(json!(answer)["status"], "unknown");
        assert_eq!(stats.execution.unwrap().scope, "full");
    }
}

#[test]
fn cold_then_repeat_then_new_session() {
    let tmp = fixture();
    let t = tmp.path();
    let s = session(t, true, Strategy::Auto);
    let (answer, first) = call(&s);
    assert_eq!(first["execution"]["reason"], "cold_start");
    assert_eq!(first["execution"]["selected"], "fresh");
    assert_eq!(first["io"]["scans"], 2);
    let (second, stats) = call(&s);
    assert_eq!(answer, second);
    assert_eq!(stats["execution"]["observations"], 1);
    assert_eq!(stats["execution"]["selected"], "fresh");
    assert!(!t.join("cache.sqlite").exists());
    assert_eq!(
        call(&session(t, true, Strategy::Auto)).1["execution"]["observations"],
        0
    );
}

#[test]
fn switch_policies_rebind_and_refresh_evidence() {
    let tmp = fixture();
    let t = tmp.path();
    let auto = session(t, true, Strategy::Auto);
    let fresh = session(t, true, Strategy::Fresh);
    let db = session(t, true, Strategy::Persistent);
    let expected = call(&fresh).0;
    assert_eq!(call(&db).0, expected);
    assert_eq!(
        call(&session(t, true, Strategy::Persistent)).1["reused_facts"],
        3
    );
    for (i, src) in [
        "# moved\nN = 10\n",
        "N = 12\n",
        "N = unknown()\n",
        "N = 14\n",
    ]
    .iter()
    .enumerate()
    {
        fs::write(t.join("src/cfg.py"), src).unwrap();
        let answer = call(&fresh).0;
        assert_eq!(call(&auto).0, answer);
        assert_eq!(call(&db).0, answer);
        if i == 0 {
            assert_eq!(answer["evidence"][0]["line"], 2);
        }
        if i == 2 {
            assert_eq!(answer["status"], "unknown");
            assert!(answer.get("value").is_none());
        }
    }
    fs::rename(t.join("src/cfg.py"), t.join("src/next.py")).unwrap();
    assert_eq!(call(&auto).0["status"], "unknown");
    fs::write(t.join("src/app.py"), "from next import N\nX = N * 3\n").unwrap();
    assert_eq!(call(&db).0, call(&auto).0);
    assert_eq!(call(&db).0["evidence"][0]["relative_path"], "next.py");
}

#[test]
fn concurrent_history_never_replaces_verification() {
    let tmp = fixture();
    let s = session(tmp.path(), true, Strategy::Auto);
    std::thread::scope(|threads| {
        for _ in 0..8 {
            threads.spawn(|| {
                let (answer, stats) = call(&s);
                assert_eq!(answer["value"], 30);
                assert_eq!(stats["files_read"], 4);
            });
        }
    });
    fs::remove_file(tmp.path().join("src/cfg.py")).unwrap();
    let (answer, stats) = call(&s);
    assert_eq!(answer["status"], "unknown");
    assert_eq!(stats["execution"]["observations"], 8);
    assert!(answer.get("evidence").is_none());
}

#[test]
fn required_database_failure_is_never_retried_as_fresh() {
    let tmp = fixture();
    let t = tmp.path();
    fs::write(t.join("cache.sqlite"), b"unrecognized cache image").unwrap();
    let (answer, stats) = call(&session(t, false, Strategy::Persistent));
    assert_eq!(answer["status"], "unknown");
    assert_eq!(stats["execution"]["selected"], "persistent");
    assert_eq!(call(&session(t, false, Strategy::Fresh)).0["value"], 30);
}
