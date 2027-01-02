use kive_core::{run_with_options, QueryOptions, Request};
use serde_json::{json, Value};
use std::fs;
use std::path::Path;
use tempfile::TempDir;

fn fixture() -> TempDir {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("src");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("base.py"), "X = 5\n").unwrap();
    fs::write(
        root.join("app.py"),
        "from base import X\nA = X + X\nZ = A * X\n",
    )
    .unwrap();
    fs::write(root.join("other.py"), "N = 0\n").unwrap();
    tmp
}

fn fact(tmp: &Path, symbol: &str, scoped: bool, db: bool) -> (Value, Value) {
    let (result, stats, _) = run_with_options(
        &tmp.join("src"),
        Request::InspectFact { symbol },
        db.then_some(tmp.join("facts.db").as_path()),
        QueryOptions {
            scoped,
            metrics: true,
            ..Default::default()
        },
    );
    (json!(result), json!(stats))
}

fn check(tmp: &Path, value: Option<i64>) -> (Value, Value) {
    let pair = fact(tmp, "app.Z", true, true);
    assert_eq!(pair.0, fact(tmp, "app.Z", false, false).0);
    assert_eq!(pair.0["value"].as_i64(), value);
    if value.is_none() {
        assert!(
            matches!(pair.0["status"].as_str(), Some("unknown" | "restricted")),
            "expected unknown or restricted, got {}",
            pair.0
        );
        assert!(pair.0.get("evidence").is_none());
    }
    pair
}

#[test]
fn diamond_is_read_twice_per_module_and_unseen_rows_survive() {
    let tmp = fixture();
    let tmp = tmp.path();
    assert_eq!(fact(tmp, "other.N", false, true).0["value"], 0);
    let (_, s) = check(tmp, Some(50));
    assert_eq!(s["files_read"], 4);
    assert_eq!(s["parses"], 0);
    assert_eq!(s["io"]["scans"], 2);
    assert_eq!(s["io"]["hashes"], 2);
    assert_eq!(s["io"]["validation_reads"], 2);
    assert_eq!(
        s["io"]["source_bytes"].as_u64(),
        s["io"]["hashed_bytes"].as_u64().map(|v| v * 2)
    );
    assert_eq!(fact(tmp, "other.N", true, true).1["reused_facts"], 1);
    fs::write(tmp.join("src/other.py"), "N = 2\n").unwrap();
    assert_eq!(check(tmp, Some(50)).1["changed_modules"], json!([]));
    assert_eq!(fact(tmp, "other.N", true, true).0["value"], 2);
}

#[test]
fn scoped_rebind_relocate_delete_and_recover() {
    let tmp = fixture();
    let tmp = tmp.path();
    let root = tmp.join("src");
    check(tmp, Some(50));
    fs::write(root.join("base.py"), "# moved\nX = 5\n").unwrap();
    let (answer, s) = check(tmp, Some(50));
    assert_eq!(answer["evidence"][0]["line"], 2);
    assert_eq!(s["reused_facts"], 4);
    assert_eq!(s["io"]["invalidated"], 4);
    fs::rename(root.join("base.py"), root.join("next.py")).unwrap();
    check(tmp, None);
    fs::write(
        root.join("app.py"),
        "from next import X\nA = X + X\nZ = A * X\n",
    )
    .unwrap();
    assert_eq!(
        check(tmp, Some(50)).0["evidence"][0]["relative_path"],
        "next.py"
    );
    fs::write(root.join("next.py"), "X = 7\n").unwrap();
    check(tmp, Some(98));
    fs::remove_file(root.join("next.py")).unwrap();
    check(tmp, None);
    fs::write(root.join("next.py"), "X = 6\n").unwrap();
    check(tmp, Some(72));
}

#[test]
fn negative_candidates_and_exclusions_are_rechecked() {
    let tmp = fixture();
    let tmp = tmp.path();
    let root = tmp.join("src");
    check(tmp, Some(50));
    fs::create_dir(root.join("base")).unwrap();
    check(tmp, None);
    fs::remove_dir(root.join("base")).unwrap();
    fs::write(root.join(".ignore"), "base.py\n").unwrap();
    check(tmp, None);
    fs::remove_file(root.join(".ignore")).unwrap();
    // KI-21: bare '# credential' comment stays discoverable, while actual secret assignment is restricted.
    fs::write(root.join("base.py"), "X = 8\n# credential\n").unwrap();
    check(tmp, Some(128));
    fs::write(root.join("base.py"), "X = 8\npassword = 's3cr3tValue!99'\n").unwrap();
    check(tmp, None);
    fs::write(root.join("base.py"), "X = 8\n").unwrap();
    check(tmp, Some(128));
    fs::rename(root.join("base.py"), root.join("temp.py")).unwrap();
    fs::rename(root.join("temp.py"), root.join("Base.py")).unwrap();
    check(tmp, None);
}

#[test]
fn scoped_scope_is_explicit_and_does_not_change_default() {
    let tmp = fixture();
    let tmp = tmp.path();
    fs::write(tmp.join("src/other.py"), "N = (\n").unwrap();
    assert_eq!(fact(tmp, "app.Z", false, true).0["status"], "unknown");
    let (answer, stats) = fact(tmp, "app.Z", true, true);
    assert_eq!(answer["value"], 50);
    assert_eq!(stats["io"]["scoped"], true);
    fs::write(tmp.join("src/base.py"), "X = (\n").unwrap();
    assert_eq!(fact(tmp, "app.Z", true, true).0["status"], "unknown");
}

#[test]
fn scoped_rollback_and_checksum_failure_do_not_serve_old_proofs() {
    let tmp = fixture();
    let tmp = tmp.path();
    check(tmp, Some(50));
    let mut conn = rusqlite::Connection::open(tmp.join("facts.db")).unwrap();
    {
        let tx = conn.transaction().unwrap();
        tx.execute("DELETE FROM files", []).unwrap();
    }
    assert_eq!(check(tmp, Some(50)).1["parses"], 0);
    conn.execute("UPDATE facts SET value=7", []).unwrap();
    let answer = fact(tmp, "app.Z", true, true).0;
    assert_eq!(answer["status"], "unknown");
    assert!(answer.get("value").is_none());
    assert_eq!(fact(tmp, "app.Z", true, false).0["value"], 50);
}

#[test]
fn hard_links_cannot_import_external_bytes_or_redirect_sqlite_writes() {
    let tmp = fixture();
    let tmp = tmp.path();
    let outside = tmp.join("other");
    fs::write(&outside, "X = 9\n").unwrap();
    fs::hard_link(&outside, tmp.join("src/alias.py")).unwrap();
    for scoped in [true, false] {
        assert_eq!(fact(tmp, "alias.X", scoped, false).0["status"], "unknown");
    }
    let inside = tmp.join("src/empty");
    fs::write(&inside, []).unwrap();
    for file in [
        "facts.db",
        "facts.db-journal",
        "facts.db-wal",
        "facts.db-shm",
    ] {
        let path = tmp.join(file);
        fs::hard_link(&inside, &path).unwrap();
        assert_eq!(fact(tmp, "app.Z", true, true).0["status"], "unknown");
        assert_eq!(fs::metadata(&inside).unwrap().len(), 0);
        fs::remove_file(path).unwrap();
    }
}

fn balanced_sum(terms: &[&str]) -> String {
    if terms.len() == 1 {
        return terms[0].to_owned();
    }
    let mid = terms.len() / 2;
    format!(
        "({} + {})",
        balanced_sum(&terms[..mid]),
        balanced_sum(&terms[mid..])
    )
}

#[test]
fn duplicate_references_match_full_and_persistent_at_visit_boundary() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("src");
    fs::create_dir(&root).unwrap();

    // Under MAX_VISITS (4096) with heavy duplicate references to A:
    // discovery visits only unique bindings (m.X and m.A = 2).
    let under_terms = vec!["A"; 256];
    fs::write(
        root.join("m.py"),
        format!("A = 1\nX = {}\n", balanced_sum(&under_terms)),
    )
    .unwrap();
    let fresh_under = fact(tmp.path(), "m.X", false, false);
    let pers_under = fact(tmp.path(), "m.X", false, true);
    let scoped_under = fact(tmp.path(), "m.X", true, true);
    assert_eq!(fresh_under.0["value"], 256);
    assert_eq!(pers_under.0, fresh_under.0);
    assert_eq!(scoped_under.0, fresh_under.0);
    assert_eq!(scoped_under.1["io"]["discovery_visits"], 2);

    // Over MAX_VISITS at parse/compile time (2048 terms -> 4095+ expr visits):
    // Expression::compile stores Err, so discovery visits only m.X (1 visit)
    // and scoped matches full's exact verifier error.
    let over_terms = vec!["A"; 2048];
    fs::write(
        root.join("m.py"),
        format!("A = 1\nX = {}\n", balanced_sum(&over_terms)),
    )
    .unwrap();
    let fresh_over = fact(tmp.path(), "m.X", false, false);
    let pers_over = fact(tmp.path(), "m.X", false, true);
    let scoped_over = fact(tmp.path(), "m.X", true, true);
    assert_eq!(fresh_over.0["status"], "unknown");
    assert_eq!(
        fresh_over.0["reason"],
        "expression depth or traversal limit exceeded"
    );
    assert_eq!(pers_over.0, fresh_over.0);
    assert_eq!(scoped_over.0, fresh_over.0);
    assert_eq!(scoped_over.1["io"]["discovery_visits"], 1);

    // Each T_i compiles well under MAX_VISITS (128 refs to A -> ~382 expr visits,
    // depth 14), so discovery visits all unique bindings (14 total) and only
    // verifier.rs hits MAX_VISITS across T0..T11 (matching fresh and persistent).
    let mut lines = vec!["A = 1".to_owned()];
    let chunk = vec!["A"; 128];
    let expr = balanced_sum(&chunk);
    for i in 0..12 {
        lines.push(format!("T{i} = {expr}"));
    }
    let names: Vec<String> = (0..12).map(|i| format!("T{i}")).collect();
    let refs: Vec<&str> = names.iter().map(String::as_str).collect();
    lines.push(format!("X = {}", balanced_sum(&refs)));
    fs::write(root.join("m.py"), format!("{}\n", lines.join("\n"))).unwrap();
    let fresh_v = fact(tmp.path(), "m.X", false, false);
    let pers_v = fact(tmp.path(), "m.X", false, true);
    let scoped_v = fact(tmp.path(), "m.X", true, true);
    assert_eq!(fresh_v.0["status"], "unknown");
    assert_eq!(
        fresh_v.0["reason"],
        "expression depth or traversal limit exceeded"
    );
    assert_eq!(pers_v.0, fresh_v.0);
    assert_eq!(scoped_v.0, fresh_v.0);
    assert_eq!(scoped_v.1["io"]["discovery_visits"], 14);
}
