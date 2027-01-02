//! M5.3.2 stage-by-stage persistence pipeline profiler (ignored diagnostic test).
use crate::{
    execute_with_tiers, reader::Analysis, store, workspace, Metrics, QueryOptions, Request,
    Session, Stats, Strategy,
};
use rusqlite::{Connection, OpenFlags, TransactionBehavior};
use std::time::{Duration, Instant};

fn gen_settings_py(lines: usize, minutes: i64) -> String {
    let mut out = String::new();
    let target_idx = lines / 6;
    let mut i = 0;
    let mut emitted_target = false;
    while out.lines().count() < lines {
        if !emitted_target && i >= target_idx {
            out.push_str(&format!("MINUTES = {minutes}\n"));
            emitted_target = true;
            continue;
        }
        match i % 4 {
            0 => out.push_str(&format!("HTTP_PORT_{i:03} = {}\n", 8000 + i)),
            1 => out.push_str(&format!("TIMEOUT_A_{i:03} = {}\n", 10 + (i % 50))),
            2 => out.push_str(&format!(
                "TIMEOUT_B_{i:03} = TIMEOUT_A_{:03} * {}\n",
                i - 1,
                2 + (i % 5)
            )),
            _ => out.push_str(&format!("LIMIT_{i:03} = {}\n", 100 + i * 3)),
        }
        i += 1;
    }
    out
}

fn gen_session_py() -> String {
    "from settings import MINUTES\n\
     PORT = 8080\n\
     TTL_SECONDS = MINUTES * 60\n"
        .into()
}

fn us(d: Duration) -> f64 {
    d.as_secs_f64() * 1e6
}

fn median(mut xs: Vec<f64>) -> f64 {
    xs.sort_by(|a, b| a.total_cmp(b));
    xs[xs.len() / 2]
}

fn profile_size(lines: usize, reps: usize) {
    let settings = gen_settings_py(lines, 30);
    let settings_edit = gen_settings_py(lines, 45);
    let session = gen_session_py();
    println!(
        "\n=== SIZE {lines}L (settings={} B, session={} B, reps={reps}) ===",
        settings.len(),
        session.len()
    );

    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&tree_sitter_python::LANGUAGE.into())
        .unwrap();
    let parsed_ref = Analysis::parse(&mut parser, "settings", &settings).unwrap();
    let json_bytes = serde_json::to_vec(&parsed_ref).unwrap();
    let json_len = json_bytes.len();
    let digest = blake3::hash(settings.as_bytes()).to_hex().to_string();

    let (mut hash_t, mut parse_t, mut ser_t, mut cksum_t, mut deser_t) =
        (vec![], vec![], vec![], vec![], vec![]);
    for _ in 0..reps {
        let t = Instant::now();
        let _ = blake3::hash(settings.as_bytes()).to_hex().to_string();
        hash_t.push(us(t.elapsed()));

        let t = Instant::now();
        let a = Analysis::parse(&mut parser, "settings", &settings).unwrap();
        parse_t.push(us(t.elapsed()));

        let t = Instant::now();
        let b = serde_json::to_vec(&a).unwrap();
        ser_t.push(us(t.elapsed()));

        let t = Instant::now();
        let _ = blake3::Hasher::new()
            .update(digest.as_bytes())
            .update(&b)
            .finalize()
            .to_hex()
            .to_string();
        cksum_t.push(us(t.elapsed()));

        let t = Instant::now();
        let _: Analysis = serde_json::from_slice(&b).unwrap();
        deser_t.push(us(t.elapsed()));
    }
    println!(
        "  micro (med us): hash={:.1}  parse={:.1}  ser_json={:.1} ({} B)  cksum={:.1}  deser_json={:.1}",
        median(hash_t),
        median(parse_t),
        median(ser_t),
        json_len,
        median(cksum_t),
        median(deser_t)
    );

    let (
        mut preflight_t,
        mut branch_t,
        mut inv_open_t,
        mut inv_sel_t,
        mut open_cold_t,
        mut begin_wr_t,
        mut begin_ro_t,
        mut drop_ro_t,
        mut inv_cold_t,
        mut save_t,
        mut has_blob_t,
        mut load_blob_t,
        mut inv_chg_t,
        mut commit_init_t,
        mut commit_del_full_t,
        mut commit_wal_full_t,
        mut commit_wal_normal_t,
        mut commit_del_normal_t,
    ) = (
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
        vec![],
    );
    let (mut c_init, mut c_rep, mut e_rep, mut d_init, mut d_rep, mut d_chg, mut d_del) =
        (vec![], vec![], vec![], vec![], vec![], vec![], vec![]);

    for _ in 0..reps {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("settings.py"), &settings).unwrap();
        std::fs::write(root.join("session.py"), &session).unwrap();
        let db = tmp.path().join("cache.sqlite");
        let opts = QueryOptions {
            scoped: true,
            metrics: true,
            large_workspace: false,
        };

        let t = Instant::now();
        let _ = store::validate_cache_path_with_id(&root, &db).unwrap();
        preflight_t.push(us(t.elapsed()));

        let t = Instant::now();
        let br = workspace::branch(&root, &mut Metrics::default()).unwrap();
        branch_t.push(us(t.elapsed()));

        let t = Instant::now();
        let mut st_io = Stats::default();
        let mut view = workspace::Inventory::open(&root, false, &mut st_io.io).unwrap();
        inv_open_t.push(us(t.elapsed()));
        let t = Instant::now();
        let _ = view.selected("settings", &mut st_io).unwrap();
        inv_sel_t.push(us(t.elapsed()));

        let t = Instant::now();
        let mut conn = store::open(&root, &db).unwrap();
        open_cold_t.push(us(t.elapsed()));

        {
            let t = Instant::now();
            let st = store::Store::begin(&mut conn, &root, &br).unwrap();
            begin_wr_t.push(us(t.elapsed()));

            let t = Instant::now();
            let _ = st.invalidate(&["settings".into()]).unwrap();
            inv_cold_t.push(us(t.elapsed()));

            let t = Instant::now();
            st.save_analysis("settings", &digest, &parsed_ref).unwrap();
            save_t.push(us(t.elapsed()));

            let t = Instant::now();
            st.tx.commit().unwrap();
            commit_init_t.push(us(t.elapsed()));
        }

        // Read-only begin + load + drop (fresh connection handle to isolate read path)
        {
            let mut conn_ro = store::open(&root, &db).unwrap();
            let t = Instant::now();
            let st = store::Store::begin(&mut conn_ro, &root, &br).unwrap();
            begin_ro_t.push(us(t.elapsed()));

            let t = Instant::now();
            let _ = st.digest("settings").unwrap();
            has_blob_t.push(us(t.elapsed()));

            let t = Instant::now();
            let _ = st.analysis("settings", &digest).unwrap();
            load_blob_t.push(us(t.elapsed()));

            let t = Instant::now();
            drop(st);
            drop_ro_t.push(us(t.elapsed()));
        }

        // Steady-state 1-module rewrite commit (change phase)
        let new_digest = blake3::hash(settings_edit.as_bytes()).to_hex().to_string();
        let parsed_edit = Analysis::parse(&mut parser, "settings", &settings_edit).unwrap();
        {
            let mut conn_chg = store::open(&root, &db).unwrap();
            let st = store::Store::begin(&mut conn_chg, &root, &br).unwrap();
            let t = Instant::now();
            let _ = st.invalidate(&["settings".into()]).unwrap();
            inv_chg_t.push(us(t.elapsed()));
            st.save_analysis("settings", &new_digest, &parsed_edit)
                .unwrap();
            let t = Instant::now();
            st.tx.commit().unwrap();
            commit_del_full_t.push(us(t.elapsed()));
        }
        drop(conn);

        // Journal/sync commit cost comparison (DIAGNOSTIC ONLY)
        for (label, pragma, out_vec) in [
            (
                "wal_full",
                "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;",
                &mut commit_wal_full_t,
            ),
            (
                "wal_normal",
                "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
                &mut commit_wal_normal_t,
            ),
            (
                "del_normal",
                "PRAGMA journal_mode=DELETE; PRAGMA synchronous=NORMAL;",
                &mut commit_del_normal_t,
            ),
        ] {
            let p = tmp.path().join(format!("{label}.sqlite"));
            let mut c = Connection::open_with_flags(
                &p,
                OpenFlags::SQLITE_OPEN_READ_WRITE
                    | OpenFlags::SQLITE_OPEN_CREATE
                    | OpenFlags::SQLITE_OPEN_NOFOLLOW,
            )
            .unwrap();
            c.execute_batch(pragma).unwrap();
            {
                let st = store::Store::begin(&mut c, &root, &br).unwrap();
                st.save_analysis("settings", &digest, &parsed_ref).unwrap();
                st.tx.commit().unwrap();
            }
            drop(c);
            let c2 = Connection::open_with_flags(
                &p,
                OpenFlags::SQLITE_OPEN_READ_WRITE
                    | OpenFlags::SQLITE_OPEN_CREATE
                    | OpenFlags::SQLITE_OPEN_NOFOLLOW,
            )
            .unwrap();
            let mut c2 = c2;
            c2.execute_batch(pragma).unwrap();
            let tx = c2
                .transaction_with_behavior(TransactionBehavior::Immediate)
                .unwrap();
            tx.execute("DELETE FROM files WHERE module='settings'", [])
                .unwrap();
            let bytes = serde_json::to_vec(&parsed_edit).unwrap();
            let ck = blake3::Hasher::new()
                .update(new_digest.as_bytes())
                .update(&bytes)
                .finalize()
                .to_hex()
                .to_string();
            tx.execute(
                "INSERT INTO files(scope,module,digest,analysis,checksum) VALUES(1,'settings',?1,?2,?3)",
                rusqlite::params![new_digest, bytes, ck],
            )
            .unwrap();
            let t = Instant::now();
            tx.commit().unwrap();
            out_vec.push(us(t.elapsed()));
        }

        // End-to-end kive-core query timings
        let t = Instant::now();
        let _ = execute_with_tiers(
            &root,
            Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            },
            None,
            opts,
            false,
            None,
            None,
            false,
        );
        c_init.push(us(t.elapsed()));
        let t = Instant::now();
        let _ = execute_with_tiers(
            &root,
            Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            },
            None,
            opts,
            false,
            None,
            None,
            false,
        );
        c_rep.push(us(t.elapsed()));

        let db2 = tmp.path().join("d.sqlite");
        let sess_d = Session::new(
            root.clone(),
            Some(db2),
            opts,
            false,
            Some(Strategy::Persistent),
        )
        .unwrap();
        let t = Instant::now();
        let _ = sess_d.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        d_init.push(us(t.elapsed()));
        let t = Instant::now();
        let _ = sess_d.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        d_rep.push(us(t.elapsed()));
        std::fs::write(root.join("settings.py"), &settings_edit).unwrap();
        let t = Instant::now();
        let _ = sess_d.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        d_chg.push(us(t.elapsed()));
        std::fs::remove_file(root.join("settings.py")).unwrap();
        let t = Instant::now();
        let _ = sess_d.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        d_del.push(us(t.elapsed()));
        drop(sess_d);

        std::fs::write(root.join("settings.py"), &settings).unwrap();
        let sess_e = Session::new(root.clone(), None, opts, false, Some(Strategy::Memory)).unwrap();
        let _ = sess_e.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        let t = Instant::now();
        let _ = sess_e.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        e_rep.push(us(t.elapsed()));
    }

    println!(
        "  fs     (med us): preflight={:.1}  branch={:.1}  inv_open={:.1}  inv_sel={:.1}",
        median(preflight_t),
        median(branch_t),
        median(inv_open_t),
        median(inv_sel_t)
    );
    println!(
        "  sqlite (med us): open_cold={:.1}  begin_wr={:.1}  begin_ro={:.1}  drop_ro={:.1}  inv_cold={:.1}  inv_chg={:.1}  save={:.1}  digest={:.1}  load_blob={:.1}",
        median(open_cold_t),
        median(begin_wr_t),
        median(begin_ro_t),
        median(drop_ro_t),
        median(inv_cold_t),
        median(inv_chg_t),
        median(save_t),
        median(has_blob_t),
        median(load_blob_t)
    );
    println!(
        "  commit (med us): init_del_FULL={:.1}  chg_del_FULL(cur)={:.1}  wal_FULL={:.1}  wal_NORMAL={:.1}  del_NORMAL={:.1}",
        median(commit_init_t),
        median(commit_del_full_t),
        median(commit_wal_full_t),
        median(commit_wal_normal_t),
        median(commit_del_normal_t)
    );
    println!(
        "  core   (med us): C_init={:.1}  C_rep={:.1}  E_rep={:.1}  D_init={:.1}  D_rep={:.1}  D_chg={:.1}  D_del={:.1}",
        median(c_init),
        median(c_rep),
        median(e_rep),
        median(d_init),
        median(d_rep),
        median(d_chg),
        median(d_del)
    );
}

#[test]
#[ignore]
fn m532_profile_pipeline() {
    for lines in [200, 1200] {
        profile_size(lines, 15);
    }
}
