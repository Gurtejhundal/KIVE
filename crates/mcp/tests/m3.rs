use rusqlite::Connection;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use tempfile::{tempdir, TempDir};

const PROTOCOL_VERSION: &str = "2025-11-25";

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

    fn rename(&self, from: &str, to: &str) {
        fs::rename(
            self.root.join(format!("{from}.py")),
            self.root.join(format!("{to}.py")),
        )
        .unwrap();
    }
}

struct McpClient {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
    next_id: i64,
}

impl McpClient {
    fn spawn(root: &Path, db: Option<&Path>, fresh: bool, max_bytes: Option<usize>) -> Self {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
        cmd.arg("--root").arg(root);
        if let Some(db) = db {
            cmd.arg("--db").arg(db);
        }
        if fresh {
            cmd.arg("--fresh");
        }
        if let Some(max_bytes) = max_bytes {
            cmd.arg("--max-bytes").arg(max_bytes.to_string());
        }
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("spawn kive-mcp");
        let stdin = child.stdin.take().unwrap();
        let stdout = BufReader::new(child.stdout.take().unwrap());
        Self {
            child,
            stdin,
            stdout,
            next_id: 1,
        }
    }

    fn send_raw(&mut self, line: &str) {
        self.stdin.write_all(line.as_bytes()).unwrap();
        if !line.ends_with('\n') {
            self.stdin.write_all(b"\n").unwrap();
        }
        self.stdin.flush().unwrap();
    }

    fn send_json(&mut self, value: &Value) {
        self.send_raw(&serde_json::to_string(value).unwrap());
    }

    fn read_json(&mut self) -> Value {
        let mut line = String::new();
        let n = self.stdout.read_line(&mut line).unwrap();
        assert!(n > 0, "unexpected EOF from kive-mcp");
        serde_json::from_str(&line)
            .unwrap_or_else(|err| panic!("invalid JSON-RPC line {line:?}: {err}"))
    }

    fn request(&mut self, method: &str, params: Option<Value>) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        let mut msg = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
        });
        if let Some(params) = params {
            msg["params"] = params;
        }
        self.send_json(&msg);
        let reply = self.read_json();
        assert_eq!(reply["id"], id, "mismatched response id: {reply}");
        reply
    }

    fn initialize(&mut self) -> Value {
        let reply = self.request(
            "initialize",
            Some(json!({
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": { "name": "kive-m3-test", "version": "0.1.0" }
            })),
        );
        self.send_json(&json!({
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        }));
        reply
    }

    fn call_tool(&mut self, name: &str, arguments: Value) -> (Value, bool, String) {
        let reply = self.request(
            "tools/call",
            Some(json!({
                "name": name,
                "arguments": arguments
            })),
        );
        assert!(
            reply.get("error").is_none(),
            "unexpected protocol error: {reply}"
        );
        let result = &reply["result"];
        let is_error = result["isError"].as_bool().unwrap_or(false);
        let text = result["content"][0]["text"].as_str().unwrap().to_owned();
        let structured = result["structuredContent"].clone();
        let parsed_text: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(
            parsed_text, structured,
            "text content must mirror structuredContent"
        );
        (structured, is_error, text)
    }

    fn close(self) {
        drop(self.stdin);
        let output = self.child.wait_with_output().unwrap();
        assert!(
            output.status.success(),
            "kive-mcp exited with {:?}, stderr={}",
            output.status,
            String::from_utf8_lossy(&output.stderr)
        );
    }
}

fn strip_diagnostics(mut value: Value) -> Value {
    if let Some(obj) = value.as_object_mut() {
        obj.remove("diagnostics");
    }
    value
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
fn initialization_discovery_and_read_only_surface() {
    let f = Fixture::new();
    let mut client = McpClient::spawn(&f.root, None, false, None);
    let init = client.initialize();
    let result = &init["result"];
    assert_eq!(result["protocolVersion"], PROTOCOL_VERSION);
    assert_eq!(result["serverInfo"]["name"], "kive-mcp");
    assert!(result["capabilities"]["tools"].is_object());
    assert!(result["capabilities"].get("resources").is_none());
    assert!(result["capabilities"].get("prompts").is_none());

    let root_str = f.root.to_string_lossy().to_string();
    let init_text = init.to_string();
    assert!(
        !init_text.contains(&root_str),
        "workspace path must not leak: {init_text}"
    );

    let list = client.request("tools/list", None);
    let tools = list["result"]["tools"].as_array().unwrap();
    let names: Vec<&str> = tools.iter().map(|t| t["name"].as_str().unwrap()).collect();
    assert_eq!(
        names,
        vec!["find_source", "inspect_fact", "inspect_provenance"]
    );
    for tool in tools {
        assert_eq!(tool["annotations"]["readOnlyHint"], true);
        assert_eq!(tool["annotations"]["destructiveHint"], false);
        assert_eq!(tool["annotations"]["idempotentHint"], true);
        assert_eq!(tool["annotations"]["openWorldHint"], false);
        assert_eq!(tool["inputSchema"]["type"], "object");
        assert_eq!(tool["outputSchema"]["type"], "object");
    }

    let cursor_err = client.request("tools/list", Some(json!({ "cursor": "abc" })));
    assert_eq!(cursor_err["error"]["code"], -32602);
    client.close();
}

#[test]
fn supports_modern_discover_protocol_2026_07_28() {
    let f = Fixture::new();
    let mut client = McpClient::spawn(&f.root, None, false, None);
    let reply = client.request(
        "server/discover",
        Some(json!({
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {
                    "name": "kive-m3-modern",
                    "version": "0.1.0"
                }
            }
        })),
    );
    assert!(
        reply.get("error").is_none(),
        "server/discover should succeed: {reply}"
    );
    let versions = reply["result"]["supportedVersions"].as_array().unwrap();
    assert!(versions.iter().any(|v| v == "2026-07-28"));
    assert!(versions.iter().any(|v| v == "2025-11-25"));
    assert_eq!(reply["result"]["resultType"], "complete");

    let fact = client.request(
        "tools/call",
        Some(json!({
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {
                    "name": "kive-m3-modern",
                    "version": "0.1.0"
                }
            },
            "name": "inspect_fact",
            "arguments": { "symbol": "session.TTL_SECONDS" }
        })),
    );
    assert!(
        fact.get("error").is_none(),
        "modern tools/call failed: {fact}"
    );
    assert_eq!(fact["result"]["resultType"], "complete");
    assert_eq!(fact["result"]["structuredContent"]["value"], 1800);
    client.close();
}

#[test]
fn matches_core_engine_and_exact_evidence() {
    let f = Fixture::new();
    let mut client = McpClient::spawn(&f.root, Some(&f.db), false, None);
    client.initialize();

    for depth in [0u8, 1u8] {
        let (mcp, is_error, _) =
            client.call_tool("find_source", json!({ "query": "payment", "depth": depth }));
        assert!(!is_error, "{mcp}");
        let expected = serde_json::to_value(kive_core::query(
            &f.root,
            kive_core::Request::FindSource {
                query: "payment",
                depth,
            },
        ))
        .unwrap();
        assert_eq!(strip_diagnostics(mcp.clone()), expected);
        for item in mcp["excerpts"].as_array().unwrap() {
            exact(&f.root, item);
        }
    }

    let (fact, is_error, _) =
        client.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error, "{fact}");
    let expected = serde_json::to_value(kive_core::query(
        &f.root,
        kive_core::Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        },
    ))
    .unwrap();
    assert_eq!(strip_diagnostics(fact.clone()), expected);
    assert_eq!(fact["value"], 1800);
    assert_eq!(fact["diagnostics"]["mode"], "persistent");
    for item in fact["evidence"].as_array().unwrap() {
        exact(&f.root, item);
    }

    // Ambiguous source query
    f.write("extra", "def calculate_payment():\n    pass\n");
    let (amb, is_error, _) = client.call_tool("find_source", json!({ "query": "payment" }));
    assert!(is_error);
    assert_eq!(amb["status"], "ambiguous");
    assert!(amb.get("value").is_none());
    let expected_amb = serde_json::to_value(kive_core::query(
        &f.root,
        kive_core::Request::FindSource {
            query: "payment",
            depth: 0,
        },
    ))
    .unwrap();
    assert_eq!(strip_diagnostics(amb), expected_amb);

    // M5.5 python-flat-v4 verifies typed string constants while rejecting missing/dynamic symbols.
    let (theme, is_error, _) =
        client.call_tool("inspect_fact", json!({ "symbol": "settings.THEME" }));
    assert!(!is_error);
    assert_eq!(theme["status"], "verified");
    assert_eq!(theme["scope"], "static_string_expression");
    assert!(theme["value"].is_string());
    let (unk, is_error, _) =
        client.call_tool("inspect_fact", json!({ "symbol": "settings.MISSING" }));
    assert!(is_error);
    assert_eq!(unk["status"], "unknown");
    assert!(unk.get("value").is_none());
    assert!(unk.get("evidence").is_none());

    client.close();
}

#[test]
fn persists_across_restart_and_exposes_provenance_without_cached_values() {
    let f = Fixture::new();

    // Server 1: provenance before DB exists must not create DB file.
    let mut c1 = McpClient::spawn(&f.root, Some(&f.db), false, None);
    c1.initialize();
    let (before, is_error, _) = c1.call_tool(
        "inspect_provenance",
        json!({ "symbol": "session.TTL_SECONDS" }),
    );
    assert!(!is_error, "{before}");
    assert_eq!(before["cache_state"], "not_initialized");
    assert!(
        !f.db.exists(),
        "inspect_provenance must not create SQLite DB"
    );
    assert!(before["symbol_provenance"].get("value").is_none());

    let (first, is_error, _) =
        c1.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(first["value"], 1800);
    assert_eq!(first["diagnostics"]["stats"]["parses"], 4);
    assert_eq!(first["diagnostics"]["stats"]["arithmetic"], 1);
    assert!(f.db.exists());

    let conn = Connection::open(&f.db).unwrap();
    let app_id: i64 = conn
        .query_row("PRAGMA application_id", [], |r| r.get(0))
        .unwrap();
    assert_eq!(app_id, 0x4b453032);
    drop(conn);

    let (prov, is_error, _) = c1.call_tool(
        "inspect_provenance",
        json!({ "symbol": "settings.MINUTES" }),
    );
    assert!(!is_error, "{prov}");
    assert_eq!(prov["cache_state"], "present");
    assert_eq!(prov["changed_modules"], json!([]));
    assert_eq!(prov["stored_fact_count"], 3);
    assert_eq!(prov["dirty_fact_count"], 0);
    assert_eq!(prov["edge_count"], 2);
    let sp = &prov["symbol_provenance"];
    assert_eq!(sp["candidate_state"], "clean_candidate");
    assert_eq!(sp["unverified_candidate_only"], true);
    assert_eq!(sp["affected_by_changes"], false);
    assert_eq!(sp["direct_dependents"], json!(["session.MINUTES"]));
    assert_eq!(
        sp["transitive_dependents"],
        json!(["session.MINUTES", "session.TTL_SECONDS"])
    );
    assert!(sp.get("value").is_none());
    c1.close();

    // Server 2: restart reuses all 3 facts with zero parses and zero arithmetic.
    let mut c2 = McpClient::spawn(&f.root, Some(&f.db), false, None);
    c2.initialize();
    let (second, is_error, _) =
        c2.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(second["value"], 1800);
    assert_eq!(second["diagnostics"]["stats"]["parses"], 0);
    assert_eq!(second["diagnostics"]["stats"]["reused_facts"], 3);
    assert_eq!(second["diagnostics"]["stats"]["arithmetic"], 0);
    c2.close();
}

#[test]
fn detects_modified_renamed_and_deleted_dependencies() {
    let f = Fixture::new();
    let mut c = McpClient::spawn(&f.root, Some(&f.db), false, None);
    c.initialize();
    assert_eq!(
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }))
            .0["value"],
        1800
    );

    // Modify upstream constant; inspect_provenance sees change read-only before inspect_fact refreshes.
    f.write("settings", "# moved\nMINUTES = 45\n");
    let (prov_mod, _, _) = c.call_tool(
        "inspect_provenance",
        json!({ "symbol": "session.TTL_SECONDS" }),
    );
    assert_eq!(prov_mod["modified_modules"], json!(["settings"]));
    assert_eq!(prov_mod["symbol_provenance"]["affected_by_changes"], true);
    assert!(prov_mod["symbol_provenance"].get("value").is_none());

    let (updated, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(updated["value"], 2700);
    assert_eq!(updated["evidence"][0]["line"], 2);
    assert_eq!(
        updated["diagnostics"]["stats"]["changed_modules"],
        json!(["settings"])
    );
    exact(&f.root, &updated["evidence"][0]);

    // Rename settings.py -> defaults.py without updating import: must return Unknown.
    f.rename("settings", "defaults");
    let (prov_ren, _, _) = c.call_tool(
        "inspect_provenance",
        json!({ "symbol": "session.TTL_SECONDS" }),
    );
    assert_eq!(prov_ren["deleted_modules"], json!(["settings"]));
    assert_eq!(prov_ren["added_modules"], json!(["defaults"]));
    assert_eq!(prov_ren["symbol_provenance"]["affected_by_changes"], true);

    let (missing, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(is_error);
    assert_eq!(missing["status"], "unknown");
    assert!(missing.get("value").is_none());
    assert!(missing.get("evidence").is_none());

    // Update import to renamed defaults.py with same value (45): arithmetic reused, evidence points to defaults.py.
    f.write(
        "session",
        "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    );
    let (renamed_ok, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(renamed_ok["value"], 2700);
    assert_eq!(renamed_ok["evidence"][0]["relative_path"], "defaults.py");
    exact(&f.root, &renamed_ok["evidence"][0]);

    let (prov_after_rename, _, _) =
        c.call_tool("inspect_provenance", json!({ "symbol": "session.MINUTES" }));
    assert_eq!(
        prov_after_rename["symbol_provenance"]["direct_inputs"],
        json!(["defaults.MINUTES"])
    );

    // Delete defaults.py: must return Unknown and never serve 2700.
    f.delete("defaults");
    let (deleted, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(is_error);
    assert_eq!(deleted["status"], "unknown");
    assert!(deleted.get("value").is_none());
    assert!(deleted.get("evidence").is_none());

    // Check unqueried dependent dirty tracking.
    let (prov_del, _, _) = c.call_tool(
        "inspect_provenance",
        json!({ "symbol": "session.TTL_SECONDS" }),
    );
    assert_eq!(
        prov_del["symbol_provenance"]["candidate_state"],
        "dirty_candidate"
    );
    assert_eq!(prov_del["symbol_provenance"]["affected_by_changes"], true);
    assert!(prov_del["dirty_fact_count"].as_u64().unwrap() >= 1);

    c.close();
}

#[test]
fn context_budgets_and_startup_isolation() {
    let f = Fixture::new();

    // Refuse DB inside workspace root.
    let inside = f.root.join("inside.sqlite");
    let out = Command::new(env!("CARGO_BIN_EXE_kive-mcp"))
        .arg("--root")
        .arg(&f.root)
        .arg("--db")
        .arg(&inside)
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(out.stdout.is_empty());
    assert!(!inside.exists());

    // Refuse zero max-bytes.
    let out_zero = Command::new(env!("CARGO_BIN_EXE_kive-mcp"))
        .arg("--root")
        .arg(&f.root)
        .arg("--max-bytes")
        .arg("0")
        .output()
        .unwrap();
    assert!(!out_zero.status.success());
    assert!(out_zero.stdout.is_empty());

    // Per-call tightening and server cap enforcement.
    let mut c = McpClient::spawn(&f.root, None, false, Some(4096));
    c.initialize();
    let (full, is_error, full_text) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    let exact_len = full_text.len();
    assert_eq!(full["diagnostics"]["payload_bytes"], exact_len);

    // Exact budget succeeds.
    let (_, is_error, _) = c.call_tool(
        "inspect_fact",
        json!({ "symbol": "session.TTL_SECONDS", "max_bytes": exact_len }),
    );
    assert!(!is_error);

    // Smaller budget returns Unknown and respects byte limit.
    let (tight, is_error, tight_text) = c.call_tool(
        "inspect_fact",
        json!({ "symbol": "session.TTL_SECONDS", "max_bytes": 180 }),
    );
    assert!(is_error);
    assert_eq!(tight["status"], "unknown");
    assert!(tight["reason"]
        .as_str()
        .unwrap()
        .contains("insufficient budget"));
    assert!(tight.get("value").is_none());
    assert!(
        tight_text.len() <= 180,
        "got {} bytes: {tight_text}",
        tight_text.len()
    );

    // Even tiny budget keeps server alive.
    let (tiny, is_error, _) = c.call_tool(
        "inspect_fact",
        json!({ "symbol": "session.TTL_SECONDS", "max_bytes": 1 }),
    );
    assert!(is_error);
    assert_eq!(tiny["status"], "unknown");

    // Requesting above server cap or zero is a protocol error (-32602).
    let over = c.request(
        "tools/call",
        Some(json!({
            "name": "inspect_fact",
            "arguments": { "symbol": "session.TTL_SECONDS", "max_bytes": 4097 }
        })),
    );
    assert_eq!(over["error"]["code"], -32602);
    let zero = c.request(
        "tools/call",
        Some(json!({
            "name": "inspect_fact",
            "arguments": { "symbol": "session.TTL_SECONDS", "max_bytes": 0 }
        })),
    );
    assert_eq!(zero["error"]["code"], -32602);

    // Verify private files, path traversal, and non-execution.
    fs::write(f.root.join("credentials.py"), "PRIVATE = 42\n").unwrap();
    fs::write(f.root.join("auth.py"), "API_KEY = 'example'\n").unwrap();
    let (trav, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "../settings.MINUTES" }));
    assert!(is_error);
    assert_eq!(trav["status"], "unknown");
    let (priv_err, is_error, _) = c.call_tool("find_source", json!({ "query": "PRIVATE" }));
    assert!(is_error);
    assert_eq!(priv_err["status"], "unknown");
    let (key_err, is_error, _) = c.call_tool("find_source", json!({ "query": "API_KEY" }));
    assert!(is_error);
    assert_eq!(key_err["status"], "unknown");

    f.write(
        "settings",
        "open('executed', 'w').write('ran')\nMINUTES = 30\n",
    );
    let (exec_err, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(is_error);
    assert_eq!(exec_err["status"], "unknown");
    assert!(!f.root.join("executed").exists());

    // Corrupt SQLite DB handled safely; --fresh bypasses it.
    c.close();
    fs::write(&f.db, b"not a sqlite database").unwrap();
    let mut corrupt = McpClient::spawn(&f.root, Some(&f.db), false, None);
    corrupt.initialize();
    let (cprov, _, _) = corrupt.call_tool("inspect_provenance", json!({}));
    assert_eq!(cprov["cache_state"], "corrupt");
    let (cfact, is_error, _) =
        corrupt.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(is_error);
    assert_eq!(cfact["status"], "unknown");
    corrupt.close();

    f.write("settings", "MINUTES = 30\n");
    let mut fresh = McpClient::spawn(&f.root, Some(&f.db), true, None);
    fresh.initialize();
    let (ffact, is_error, _) =
        fresh.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(ffact["value"], 1800);
    assert_eq!(ffact["diagnostics"]["mode"], "fresh");
    fresh.close();
}

#[test]
fn rejects_link_escape_over_mcp() {
    let outside = tempdir().unwrap();
    let f = Fixture::new();
    let link = f.root.join("settings.py");
    let target = outside.path().join("external.py");
    fs::write(&target, "MINUTES = 987654").unwrap();
    fs::remove_file(&link).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(&target, &link).unwrap();
    #[cfg(windows)]
    if let Err(err) = std::os::windows::fs::symlink_file(&target, &link) {
        assert_eq!(err.raw_os_error(), Some(1314));
        let status = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "New-Item -ItemType Junction -Path $env:M3_LINK -Target $env:M3_OUTSIDE -ErrorAction Stop | Out-Null",
            ])
            .env("M3_LINK", &link)
            .env("M3_OUTSIDE", outside.path())
            .status()
            .unwrap();
        assert!(status.success());
    }
    let mut c = McpClient::spawn(&f.root, Some(&f.db), false, None);
    c.initialize();
    let (fact, is_error, _) =
        c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(is_error);
    assert_eq!(fact["status"], "unknown");
    assert!(fact.get("value").is_none());
    let (src, is_error, _) = c.call_tool("find_source", json!({ "query": "MINUTES" }));
    assert!(is_error);
    assert_eq!(src["status"], "unknown");
    assert_eq!(fs::read_to_string(target).unwrap(), "MINUTES = 987654");
    c.close();
}

#[test]
fn handles_concurrent_requests_and_malformed_inputs() {
    let f = Fixture::new();
    let mut c = McpClient::spawn(&f.root, Some(&f.db), false, None);
    c.initialize();

    // Pipeline 8 mixed requests without waiting between writes.
    let requests = vec![
        (
            101,
            "inspect_fact",
            json!({ "symbol": "session.TTL_SECONDS" }),
        ),
        (
            102,
            "find_source",
            json!({ "query": "payment", "depth": 1 }),
        ),
        (
            103,
            "inspect_provenance",
            json!({ "symbol": "session.TTL_SECONDS" }),
        ),
        (
            104,
            "inspect_fact",
            json!({ "symbol": "session.TTL_SECONDS" }),
        ),
        (
            105,
            "find_source",
            json!({ "query": "payment", "depth": 0 }),
        ),
        (106, "inspect_provenance", json!({})),
        (107, "inspect_fact", json!({ "symbol": "settings.MISSING" })),
        (
            108,
            "inspect_fact",
            json!({ "symbol": "session.TTL_SECONDS" }),
        ),
    ];
    for (id, name, args) in &requests {
        c.send_json(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "tools/call",
            "params": { "name": name, "arguments": args }
        }));
    }
    let mut replies = BTreeMap::new();
    for _ in 0..requests.len() {
        let reply = c.read_json();
        let id = reply["id"].as_i64().unwrap();
        replies.insert(id, reply);
    }
    for id in [101, 104, 108] {
        assert_eq!(replies[&id]["result"]["structuredContent"]["value"], 1800);
    }
    assert_eq!(
        replies[&102]["result"]["structuredContent"]["status"],
        "source"
    );
    assert_eq!(
        replies[&103]["result"]["structuredContent"]["status"],
        "provenance"
    );
    assert_eq!(
        replies[&105]["result"]["structuredContent"]["status"],
        "source"
    );
    assert_eq!(
        replies[&106]["result"]["structuredContent"]["status"],
        "provenance"
    );
    assert_eq!(
        replies[&107]["result"]["structuredContent"]["status"],
        "unknown"
    );
    assert_eq!(replies[&107]["result"]["isError"], true);

    // Concurrent refresh after dependency change.
    f.write("settings", "MINUTES = 45\n");
    for id in 201..=206 {
        c.send_json(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "tools/call",
            "params": { "name": "inspect_fact", "arguments": { "symbol": "session.TTL_SECONDS" } }
        }));
    }
    for _ in 0..6 {
        let reply = c.read_json();
        assert_eq!(reply["result"]["structuredContent"]["value"], 2700);
    }

    // Malformed requests: unparsable JSON is ignored; invalid shape gets -32600.
    c.send_raw("{not valid json");
    c.send_raw(r#"{"hello":"world"}"#);
    let shape_err = c.read_json();
    assert_eq!(shape_err["error"]["code"], -32600);

    let unknown_method = c.request("does/not_exist", None);
    assert_eq!(unknown_method["error"]["code"], -32601);

    let unknown_tool = c.request(
        "tools/call",
        Some(json!({ "name": "cache_reset", "arguments": {} })),
    );
    assert_eq!(unknown_tool["error"]["code"], -32601);

    let missing_args = c.request("tools/call", Some(json!({ "name": "inspect_fact" })));
    assert_eq!(missing_args["error"]["code"], -32602);

    let bad_type = c.request(
        "tools/call",
        Some(
            json!({ "name": "find_source", "arguments": { "query": "payment", "depth": "deep" } }),
        ),
    );
    assert_eq!(bad_type["error"]["code"], -32602);

    let extra_field = c.request(
        "tools/call",
        Some(json!({ "name": "inspect_fact", "arguments": { "symbol": "session.TTL_SECONDS", "root": "C:/" } })),
    );
    assert_eq!(extra_field["error"]["code"], -32602);

    // Server remains healthy afterward.
    let (ok, is_error, _) = c.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!is_error);
    assert_eq!(ok["value"], 2700);
    assert_eq!(ok["diagnostics"]["stats"]["parses"], 0);
    c.close();
}

#[test]
fn seeded_mixed_edits_mcp_matches_fresh_and_oracle() {
    const SEED: u64 = 0x51ec71;
    let mut state = SEED;
    let mut draw = |limit: u64| {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (state >> 32) % limit
    };
    let f = Fixture::new();
    let mut warm_client = McpClient::spawn(&f.root, Some(&f.db), false, None);
    let mut fresh_client = McpClient::spawn(&f.root, None, false, None);
    warm_client.initialize();
    fresh_client.initialize();
    assert_eq!(
        warm_client
            .call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }))
            .0["value"],
        1800
    );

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
            let (warm, w_err, _) =
                warm_client.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
            let (fresh, f_err, _) =
                fresh_client.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
            assert_eq!(w_err, f_err);
            assert_eq!(
                strip_diagnostics(warm.clone()),
                strip_diagnostics(fresh.clone()),
                "seed {SEED} step {step} edit {edit}"
            );
            if matches!(edit, 4 | 5 | 6 | 8) {
                assert!(w_err);
                assert_eq!(warm["status"], "unknown");
                assert!(warm.get("value").is_none() && warm.get("evidence").is_none());
            } else {
                verified += 1;
                assert!(!w_err);
                assert_eq!(warm["value"], minutes * factor);
                assert_eq!(warm["evidence"][0]["relative_path"], format!("{module}.py"));
                for item in warm["evidence"].as_array().unwrap() {
                    exact(&f.root, item);
                }
            }
            for (counts, diag) in totals.iter_mut().zip([
                &warm["diagnostics"]["stats"],
                &fresh["diagnostics"]["stats"],
            ]) {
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
                    counts[n] += diag[key].as_u64().unwrap();
                }
            }
        }
    }
    assert_eq!(verified, 60);
    println!(
        "mcp seed={SEED}, 100 edits, {verified} verified, 40 unknown; reads, parses, reused, evaluated, arithmetic: warm={:?}, fresh={:?}",
        totals[0], totals[1]
    );
    warm_client.close();
    fresh_client.close();
}

#[test]
fn auto_fresh_bypasses_writer_lock_and_runs_concurrently() {
    let f = Fixture::new();
    // Seed the DB once so the file exists and has schema.
    let mut seed = McpClient::spawn(&f.root, Some(&f.db), false, None);
    seed.initialize();
    assert_eq!(
        seed.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }))
            .0["value"],
        1800
    );
    seed.close();

    // Hold an exclusive SQLite writer lock externally.
    let mut lock_conn = Connection::open(&f.db).unwrap();
    let tx = lock_conn
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .unwrap();

    // Spawn auto with --db configured (cold -> selects fresh). Requests must
    // neither wait on SQLite nor block on the server's writer semaphore.
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
    cmd.arg("--root")
        .arg(&f.root)
        .arg("--db")
        .arg(&f.db)
        .arg("--scoped")
        .arg("--strategy")
        .arg("auto")
        .arg("--metrics");
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let mut c = McpClient {
        child,
        stdin,
        stdout,
        next_id: 1,
    };
    c.initialize();
    for id in 10..14 {
        c.send_json(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "tools/call",
            "params": { "name": "inspect_fact", "arguments": { "symbol": "session.TTL_SECONDS" } }
        }));
    }
    for _ in 0..4 {
        let reply = c.read_json();
        assert!(reply.get("error").is_none(), "{reply}");
        let body = &reply["result"]["structuredContent"];
        assert_eq!(body["value"], 1800);
        assert_eq!(body["diagnostics"]["mode"], "fresh");
        assert_eq!(
            body["diagnostics"]["stats"]["execution"]["selected"],
            "fresh"
        );
    }
    c.close();
    tx.rollback().unwrap();
}

#[test]
fn compact_mode_preserves_evidence_and_reduces_payload_bytes() {
    let f = Fixture::new();
    let mut full = McpClient::spawn(&f.root, None, false, None);
    full.initialize();
    let (full_body, full_err, full_text) =
        full.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!full_err);
    full.close();

    let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
    cmd.arg("--root").arg(&f.root).arg("--compact");
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let mut compact = McpClient {
        child,
        stdin,
        stdout,
        next_id: 1,
    };
    compact.initialize();
    let (cmp_body, cmp_err, cmp_text) =
        compact.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!cmp_err);
    assert_eq!(
        strip_diagnostics(cmp_body.clone()),
        strip_diagnostics(full_body)
    );
    assert!(cmp_body["diagnostics"].get("stats").is_none());
    assert!(
        cmp_text.len() < full_text.len(),
        "compact {} must be smaller than default {}",
        cmp_text.len(),
        full_text.len()
    );
    compact.close();
}

#[test]
fn minimal_mode_single_tool_progressive_evidence_and_stale_ref_rejection() {
    let f = Fixture::new();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
    cmd.arg("--root")
        .arg(&f.root)
        .arg("--minimal")
        .arg("--scoped")
        .arg("--strategy")
        .arg("tiered")
        .arg("--db")
        .arg(&f.db);
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let mut c = McpClient {
        child,
        stdin,
        stdout,
        next_id: 1,
    };
    c.initialize();

    let list = c.request("tools/list", None);
    let list_wire = serde_json::to_vec(&list).unwrap().len();
    let tools = list["result"]["tools"].as_array().unwrap();
    assert_eq!(tools.len(), 1);
    assert_eq!(tools[0]["name"], "kive");
    assert!(tools[0].get("outputSchema").is_none());
    assert!(
        list_wire < 1500,
        "minimal tools/list wire {list_wire} must be <1500"
    );

    // 1. Default op (fact) returns tiny text-only response with no structuredContent duplicate.
    let fact_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "q": "session.TTL_SECONDS" } })),
    );
    let fact_res = &fact_reply["result"];
    assert_eq!(fact_res["isError"], false);
    assert!(fact_res.get("structuredContent").is_none());
    let fact_text = fact_res["content"][0]["text"].as_str().unwrap();
    assert!(
        fact_text.len() < 600,
        "minimal fact payload {} >= 600",
        fact_text.len()
    );
    let fact: Value = serde_json::from_str(fact_text).unwrap();
    assert_eq!(fact["status"], "verified");
    assert_eq!(fact["value"], 1800);
    let ref_id = fact["ref"].as_str().unwrap().to_owned();
    assert!(
        !f.db.exists(),
        "cheap query under tiered must not create SQLite"
    );

    // 2. Progressive evidence retrieval succeeds with exact live spans.
    let ev_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "e", "q": ref_id } })),
    );
    let ev: Value =
        serde_json::from_str(ev_reply["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(ev["status"], "evidence");
    assert_eq!(ev["value"], 1800);
    for entry in ev["evidence"].as_array().unwrap() {
        exact(&f.root, entry);
    }

    // 3. Comment-only edit keeps value 1800 but MUST invalidate the old ref digest.
    f.write("settings", "# shifted\nMINUTES = 30\n");
    let stale_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "e", "q": ref_id } })),
    );
    assert_eq!(stale_reply["result"]["isError"], true);
    let stale: Value = serde_json::from_str(
        stale_reply["result"]["content"][0]["text"]
            .as_str()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(stale["status"], "unknown");

    // 4. Value change + import switch + deletion all stay exact and never reuse stale refs.
    f.write("defaults", "MINUTES = 45\n");
    f.write(
        "session",
        "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    );
    let fact2_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "f", "q": "session.TTL_SECONDS" } })),
    );
    let fact2: Value = serde_json::from_str(
        fact2_reply["result"]["content"][0]["text"]
            .as_str()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(fact2["value"], 2700);
    let ref2 = fact2["ref"].as_str().unwrap().to_owned();
    f.delete("defaults");
    let del_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "e", "q": ref2 } })),
    );
    assert_eq!(del_reply["result"]["isError"], true);

    // 5. Source search and provenance remain accessible through the single minimal tool.
    let src_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "s", "q": "payment", "d": 1 } })),
    );
    let src: Value =
        serde_json::from_str(src_reply["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(src["status"], "source");
    assert_eq!(src["excerpts"].as_array().unwrap().len(), 2);

    let prov_reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "p" } })),
    );
    let prov: Value =
        serde_json::from_str(prov_reply["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(prov["status"], "provenance");

    // 6. Unknown tool name rejected cleanly.
    let err = c.request(
        "tools/call",
        Some(json!({ "name": "inspect_fact", "arguments": { "symbol": "session.TTL_SECONDS" } })),
    );
    assert!(err.get("error").is_some());

    c.close();

    // 7. --minimal and --compact cannot be combined.
    let status = Command::new(env!("CARGO_BIN_EXE_kive-mcp"))
        .arg("--root")
        .arg(&f.root)
        .arg("--minimal")
        .arg("--compact")
        .output()
        .unwrap();
    assert!(!status.status.success());
}

#[test]
fn minimal_inline_evidence_eviction_concurrency_and_cancel_code() {
    let f = Fixture::new();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
    cmd.arg("--root")
        .arg(&f.root)
        .arg("--minimal")
        .arg("--scoped")
        .arg("--strategy")
        .arg("tiered")
        .arg("--db")
        .arg(&f.db);
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let mut c = McpClient {
        child,
        stdin,
        stdout,
        next_id: 1,
    };
    c.initialize();

    // 1. Optional inline evidence (`e: true`) returns fact + verified evidence in one response.
    let inline_reply = c.request(
        "tools/call",
        Some(json!({
            "name": "kive",
            "arguments": { "op": "f", "q": "session.TTL_SECONDS", "e": true }
        })),
    );
    let res = &inline_reply["result"];
    assert_eq!(res["isError"], false);
    assert!(res.get("structuredContent").is_none());
    let body: Value = serde_json::from_str(res["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(body["status"], "verified");
    assert_eq!(body["value"], 1800);
    let first_ref = body["ref"].as_str().unwrap().to_owned();
    assert_eq!(body["evidence"].as_array().unwrap().len(), 3);
    for entry in body["evidence"].as_array().unwrap() {
        exact(&f.root, entry);
    }

    // 2. `e: true` rejected on non-`f` operations.
    let bad_e = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "s", "q": "payment", "e": true } })),
    );
    assert_eq!(bad_e["error"]["code"], -32602);

    // 3. Eviction past 256 refs invalidates the earliest ref cleanly.
    for _ in 0..256 {
        let id = c.next_id;
        c.next_id += 1;
        c.send_json(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "tools/call",
            "params": { "name": "kive", "arguments": { "q": "session.TTL_SECONDS" } }
        }));
    }
    for _ in 0..256 {
        let rep = c.read_json();
        assert!(rep.get("error").is_none(), "{rep}");
    }
    let evicted = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "e", "q": first_ref } })),
    );
    assert_eq!(evicted["result"]["isError"], true);
    let ev_body: Value =
        serde_json::from_str(evicted["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(ev_body["status"], "unknown");

    // 4. Malformed ref / unsupported query fail conservatively.
    let bad_ref = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "e", "q": "nonexistent" } })),
    );
    assert_eq!(bad_ref["result"]["isError"], true);
    c.close();

    // 5. Request cancellation under external SQLite writer lock returns -32800.
    let _ = Connection::open(&f.db).unwrap().execute_batch("SELECT 1");
    let mut seed = McpClient::spawn(&f.root, Some(&f.db), false, None);
    seed.initialize();
    let (sb, serr, _) = seed.call_tool("inspect_fact", json!({ "symbol": "session.TTL_SECONDS" }));
    assert!(!serr && sb["value"] == 1800);
    seed.close();

    let mut lock = Connection::open(&f.db).unwrap();
    let tx = lock
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .unwrap();
    let mut cancel_client = McpClient::spawn(&f.root, Some(&f.db), false, None);
    cancel_client.initialize();
    cancel_client.send_json(&json!({
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": { "name": "inspect_fact", "arguments": { "symbol": "session.TTL_SECONDS" } }
    }));
    std::thread::sleep(std::time::Duration::from_millis(80));
    cancel_client.send_json(&json!({
        "jsonrpc": "2.0",
        "method": "notifications/cancelled",
        "params": { "requestId": 99, "reason": "audit" }
    }));
    cancel_client.send_json(&json!({ "jsonrpc": "2.0", "id": 100, "method": "ping" }));
    let first = cancel_client.read_json();
    if first["id"] == 99 {
        assert_eq!(
            first["error"]["code"], -32800,
            "expected -32800 cancel code: {first}"
        );
        let second = cancel_client.read_json();
        assert_eq!(second["id"], 100);
    } else {
        assert_eq!(first["id"], 100);
    }
    tx.rollback().unwrap();
    cancel_client.close();
}

fn spawn_minimal_mode(
    root: &Path,
    db: Option<&Path>,
    mode: &str,
    max_bytes: Option<usize>,
) -> McpClient {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_kive-mcp"));
    cmd.arg("--root")
        .arg(root)
        .arg("--scoped")
        .arg("--minimal")
        .arg("--evidence-mode")
        .arg(mode);
    if let Some(db) = db {
        cmd.arg("--db").arg(db).arg("--strategy").arg("tiered");
    } else {
        cmd.arg("--strategy").arg("fresh");
    }
    if let Some(max_bytes) = max_bytes {
        cmd.arg("--max-bytes").arg(max_bytes.to_string());
    }
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn kive-mcp minimal");
    let stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    McpClient {
        child,
        stdin,
        stdout,
        next_id: 1,
    }
}

fn call_minimal(c: &mut McpClient, arguments: Value) -> (Value, bool, String) {
    let reply = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": arguments })),
    );
    assert!(
        reply.get("error").is_none(),
        "unexpected protocol error: {reply}"
    );
    let res = &reply["result"];
    assert!(res.get("structuredContent").is_none());
    let is_error = res["isError"].as_bool().unwrap_or(false);
    let text = res["content"][0]["text"].as_str().unwrap().to_owned();
    let parsed: Value = serde_json::from_str(&text).unwrap();
    (parsed, is_error, text)
}

#[test]
fn compact_and_compact_source_modes_audit_recovery_and_invalidation() {
    let f = Fixture::new();

    // 1. Guard: --evidence-mode compact without --minimal fails cleanly at startup.
    let status = Command::new(env!("CARGO_BIN_EXE_kive-mcp"))
        .arg("--root")
        .arg(&f.root)
        .arg("--evidence-mode")
        .arg("compact")
        .status()
        .unwrap();
    assert!(!status.success());

    // 2. Full mode preserves 128-bit k<32-hex> refs and full Excerpt objects.
    let mut full_c = spawn_minimal_mode(&f.root, None, "full", None);
    full_c.initialize();
    let (fb, ferr, _) = call_minimal(
        &mut full_c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!ferr && fb["value"] == 1800);
    let full_ref = fb["ref"].as_str().unwrap().to_owned();
    assert!(full_ref.starts_with('k') && full_ref.len() == 33);
    assert_eq!(fb["evidence"].as_array().unwrap().len(), 3);
    for entry in fb["evidence"].as_array().unwrap() {
        exact(&f.root, entry);
    }
    full_c.close();

    // 3. Compact mode emits [path, line] tuples, compact handles, and recovers full audit via op=a.
    let mut c = spawn_minimal_mode(&f.root, Some(&f.db), "compact", None);
    c.initialize();
    let (b, err, txt) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(
        !err && b["status"] == "verified" && b["value"] == 1800,
        "{b}"
    );
    let h1 = b["ref"].as_str().unwrap().to_owned();
    let parts: Vec<&str> = h1.split('-').collect();
    assert_eq!(parts.len(), 2);
    assert_eq!(parts[0].len(), 22);
    assert_eq!(parts[1], "1");
    assert!(
        !txt.contains("digest"),
        "compact payload must omit full digests: {txt}"
    );
    assert_eq!(
        b["evidence"],
        json!([["settings.py", 1], ["session.py", 1], ["session.py", 2]])
    );

    let (eb, eerr, _) = call_minimal(&mut c, json!({ "op": "e", "q": h1 }));
    assert!(!eerr && eb["status"] == "evidence" && eb["evidence"] == b["evidence"]);

    let (ab, aerr, _) = call_minimal(&mut c, json!({ "op": "a", "q": h1 }));
    assert!(
        !aerr
            && ab["status"] == "audit"
            && ab["value"] == 1800
            && ab["symbol"] == "session.TTL_SECONDS"
    );
    for entry in ab["evidence"].as_array().unwrap() {
        exact(&f.root, entry);
    }

    // e: true rejected on op=a.
    let bad_a = c.request(
        "tools/call",
        Some(json!({ "name": "kive", "arguments": { "op": "a", "q": h1, "e": true } })),
    );
    assert_eq!(bad_a["error"]["code"], -32602);

    // Invalid handle rejected.
    let (inv, ierr, _) = call_minimal(&mut c, json!({ "op": "e", "q": "deadbeef-9" }));
    assert!(ierr && inv["status"] == "unknown");

    // 4. Compact-source emits [path, line, source] tuples.
    let mut cs = spawn_minimal_mode(&f.root, None, "compact-source", None);
    cs.initialize();
    let (csb, cserr, cstxt) = call_minimal(
        &mut cs,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!cserr && csb["value"] == 1800);
    assert!(!cstxt.contains("digest"));
    assert_eq!(
        csb["evidence"][0],
        json!(["settings.py", 1, "MINUTES = 30"])
    );
    cs.close();

    // 5. Cross-session isolation: handle h1 rejected by a fresh server on the same AND different workspace.
    let mut other_same = spawn_minimal_mode(&f.root, Some(&f.db), "compact", None);
    other_same.initialize();
    let (xs, xserr, _) = call_minimal(&mut other_same, json!({ "op": "a", "q": h1 }));
    assert!(xserr && xs["status"] == "unknown");
    other_same.close();

    let f2 = Fixture::new();
    let mut other_ws = spawn_minimal_mode(&f2.root, None, "compact", None);
    other_ws.initialize();
    let (xw, xwerr, _) = call_minimal(&mut other_ws, json!({ "op": "e", "q": h1 }));
    assert!(xwerr && xw["status"] == "unknown");
    other_ws.close();

    // 6. Source modification, comment shift, equal-value rewrite, import switch, delete, restore, unsupported.
    f.write("settings", "MINUTES = 45\nTHEME = \"dark\"\n");
    let (st1, st1_err, _) = call_minimal(&mut c, json!({ "op": "a", "q": h1 }));
    assert!(st1_err && st1["status"] == "unknown");

    let (b2, err2, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!err2 && b2["value"] == 2700);
    let h2 = b2["ref"].as_str().unwrap().to_owned();

    // Comment-only shift invalidates h2 and refreshes line evidence.
    f.write("settings", "# header\nMINUTES = 45\nTHEME = \"dark\"\n");
    let (st2, st2_err, _) = call_minimal(&mut c, json!({ "op": "e", "q": h2 }));
    assert!(st2_err && st2["status"] == "unknown");
    let (b3, err3, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!err3 && b3["value"] == 2700 && b3["evidence"][0] == json!(["settings.py", 2]));
    let h3 = b3["ref"].as_str().unwrap().to_owned();

    // Equal-value rewrite invalidates h3.
    f.write(
        "settings",
        "# header\nMINUTES = 15 + 30\nTHEME = \"dark\"\n",
    );
    let (st3, st3_err, _) = call_minimal(&mut c, json!({ "op": "a", "q": h3 }));
    assert!(st3_err && st3["status"] == "unknown");
    let (b4, err4, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!err4 && b4["value"] == 2700);
    let h4 = b4["ref"].as_str().unwrap().to_owned();

    // Equal-value import switching invalidates h4 and updates path.
    f.write("defaults", "MINUTES = 45\n");
    f.write(
        "session",
        "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    );
    let (st4, st4_err, _) = call_minimal(&mut c, json!({ "op": "e", "q": h4 }));
    assert!(st4_err && st4["status"] == "unknown");
    let (b5, err5, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!err5 && b5["value"] == 2700 && b5["evidence"][0] == json!(["defaults.py", 1]));
    let h5 = b5["ref"].as_str().unwrap().to_owned();

    // Deletion & restoration.
    f.delete("defaults");
    let (del_b, del_err, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(del_err && del_b["status"] == "unknown" && del_b.get("ref").is_none());
    let (st5, st5_err, _) = call_minimal(&mut c, json!({ "op": "e", "q": h5 }));
    assert!(st5_err && st5["status"] == "unknown");
    f.write("defaults", "MINUTES = 35\n");
    let (rst_b, rst_err, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(!rst_err && rst_b["value"] == 2100);

    // Unsupported dynamic declaration.
    f.write("defaults", "MINUTES = getenv('MINUTES')\n");
    let (uns, uns_err, _) = call_minimal(
        &mut c,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(uns_err && uns["status"] == "unknown");
    c.close();

    // 7. Response budget exhaustion on compact op=f and op=a.
    f.write("defaults", "MINUTES = 30\n");
    let mut tight = spawn_minimal_mode(&f.root, None, "compact", Some(110));
    tight.initialize();
    let (tf, tferr, _) = call_minimal(
        &mut tight,
        json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
    );
    assert!(
        tferr
            && tf["status"] == "unknown"
            && tf["reason"]
                .as_str()
                .unwrap()
                .contains("insufficient budget")
    );
    let (tf2, tf2err, _) =
        call_minimal(&mut tight, json!({ "op": "f", "q": "session.TTL_SECONDS" }));
    assert!(!tf2err && tf2["value"] == 1800);
    let (ta, taerr, _) = call_minimal(&mut tight, json!({ "op": "a", "q": tf2["ref"] }));
    assert!(
        taerr
            && ta["status"] == "unknown"
            && ta["reason"]
                .as_str()
                .unwrap()
                .contains("insufficient budget")
    );
    tight.close();
}

#[test]
fn compact_seeded_mixed_edits_100_and_1100() {
    fn run_seed(seed: u64, edits: usize) -> (usize, usize) {
        let f = Fixture::new();
        let mut c = spawn_minimal_mode(&f.root, None, "compact", None);
        c.initialize();
        let mut state = seed;
        let mut next = || {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            (state >> 32) as usize
        };
        let mut verified = 0usize;
        let mut unknowns = 0usize;
        for step in 0..edits {
            let pick = next() % 10;
            let (expected_val, expected_line, expected_mod) = match pick {
                0..=3 => {
                    let m = 10 + (step % 50) as i64;
                    f.write("settings", &format!("MINUTES = {m}\nTHEME = \"dark\"\n"));
                    f.write(
                        "session",
                        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                    );
                    (Some(m * 60), 1, "settings.py")
                }
                4 => {
                    let m = 10 + (step % 50) as i64;
                    let a = m / 2;
                    let b = m - a;
                    f.write(
                        "settings",
                        &format!("# c{step}\nMINUTES = {a} + {b}\nTHEME = \"dark\"\n"),
                    );
                    f.write(
                        "session",
                        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                    );
                    (Some(m * 60), 2, "settings.py")
                }
                5 => {
                    let m = 15 + (step % 40) as i64;
                    f.write("defaults", &format!("MINUTES = {m}\n"));
                    f.write(
                        "session",
                        "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                    );
                    (Some(m * 60), 1, "defaults.py")
                }
                6 | 7 => {
                    f.write("settings", "MINUTES = getenv('MINUTES')\n");
                    f.write(
                        "session",
                        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                    );
                    (None, 0, "")
                }
                _ => {
                    let _ = fs::remove_file(f.root.join("settings.py"));
                    f.write(
                        "session",
                        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                    );
                    (None, 0, "")
                }
            };
            let (b, err, _) = call_minimal(
                &mut c,
                json!({ "op": "f", "q": "session.TTL_SECONDS", "e": true }),
            );
            match expected_val {
                Some(v) => {
                    assert!(
                        !err && b["status"] == "verified" && b["value"] == v,
                        "seed={seed} step={step}: {b}"
                    );
                    assert_eq!(b["evidence"][0], json!([expected_mod, expected_line]));
                    let (ab, aerr, _) = call_minimal(&mut c, json!({ "op": "a", "q": b["ref"] }));
                    assert!(!aerr && ab["status"] == "audit" && ab["value"] == v);
                    for entry in ab["evidence"].as_array().unwrap() {
                        exact(&f.root, entry);
                    }
                    verified += 1;
                }
                None => {
                    assert!(
                        err && b["status"] == "unknown" && b.get("value").is_none(),
                        "seed={seed} step={step}: {b}"
                    );
                    unknowns += 1;
                }
            }
        }
        c.close();
        (verified, unknowns)
    }

    let (v0, u0) = run_seed(5368945, 100);
    assert_eq!(v0 + u0, 100);
    let mut tot_v = 0;
    let mut tot_u = 0;
    for s in [100001u64, 100002, 100003, 100004, 100005] {
        let (v, u) = run_seed(s, 220);
        tot_v += v;
        tot_u += u;
    }
    assert_eq!(tot_v + tot_u, 1100);
}
