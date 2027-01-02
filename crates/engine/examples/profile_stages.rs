//! Micro-profiler measuring KIVE engine sub-stage costs in isolation.
//! Run: cargo run --release --offline --locked -p kive-core --example profile_stages
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;
use std::time::Instant;

fn median_us(mut xs: Vec<u128>) -> f64 {
    xs.sort_unstable();
    let n = xs.len();
    if n == 0 {
        return 0.0;
    }
    if n % 2 == 1 {
        xs[n / 2] as f64 / 1000.0
    } else {
        (xs[n / 2 - 1] + xs[n / 2]) as f64 / 2000.0
    }
}

fn time_n<F: FnMut()>(n: usize, mut f: F) -> f64 {
    f(); // warmup
    let mut xs = Vec::with_capacity(n);
    for _ in 0..n {
        let t0 = Instant::now();
        f();
        xs.push(t0.elapsed().as_nanos());
    }
    median_us(xs)
}

fn make_fixture(root: &Path, assignments: usize) {
    fs::create_dir_all(root).unwrap();
    let mut settings = String::new();
    for i in 0..assignments {
        settings.push_str(&format!("C{i} = {i}\n"));
    }
    settings.push_str("MINUTES = 30\n");
    fs::write(root.join("settings.py"), settings).unwrap();
    fs::write(
        root.join("session.py"),
        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    )
    .unwrap();
}

fn main() {
    let tmp = tempfile::tempdir().unwrap();
    let rounds = 40usize;
    for &assign in &[1usize, 100, 350, 1000, 2000] {
        let root = tmp.path().join(format!("src_{assign}"));
        make_fixture(&root, assign);
        let db = tmp.path().join(format!("db_{assign}.sqlite"));
        let opts = kive_core::QueryOptions {
            scoped: true,
            ..Default::default()
        };
        // Seed DB once
        let (r, _, _) = kive_core::run_with_options(
            &root,
            kive_core::Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            },
            Some(&db),
            opts,
        );
        assert!(matches!(
            r,
            kive_core::Response::Verified {
                value: kive_core::FactValue::Int(1800),
                ..
            }
        ));

        let fresh_us = time_n(rounds, || {
            let (r, _, _) = kive_core::run_with_options(
                &root,
                kive_core::Request::InspectFact {
                    symbol: "session.TTL_SECONDS",
                },
                None,
                opts,
            );
            assert!(matches!(
                r,
                kive_core::Response::Verified {
                    value: kive_core::FactValue::Int(1800),
                    ..
                }
            ));
        });
        let pers_us = time_n(rounds, || {
            let (r, _, _) = kive_core::run_with_options(
                &root,
                kive_core::Request::InspectFact {
                    symbol: "session.TTL_SECONDS",
                },
                Some(&db),
                opts,
            );
            assert!(matches!(
                r,
                kive_core::Response::Verified {
                    value: kive_core::FactValue::Int(1800),
                    ..
                }
            ));
        });
        let sess_pers = kive_core::Session::new(
            root.clone(),
            Some(db.clone()),
            opts,
            false,
            Some(kive_core::Strategy::Persistent),
        )
        .unwrap();
        let sess_mem = kive_core::Session::new(
            root.clone(),
            None,
            opts,
            false,
            Some(kive_core::Strategy::Memory),
        )
        .unwrap();
        let sess_tiered = kive_core::Session::new(
            root.clone(),
            Some(db.clone()),
            opts,
            false,
            Some(kive_core::Strategy::Tiered),
        )
        .unwrap();
        let pers_reused_us = time_n(rounds, || {
            let (r, _, _) = sess_pers.query(kive_core::Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            });
            assert!(matches!(
                r,
                kive_core::Response::Verified {
                    value: kive_core::FactValue::Int(1800),
                    ..
                }
            ));
        });
        let mem_us = time_n(rounds, || {
            let (r, _, _) = sess_mem.query(kive_core::Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            });
            assert!(matches!(
                r,
                kive_core::Response::Verified {
                    value: kive_core::FactValue::Int(1800),
                    ..
                }
            ));
        });
        let tiered_us = time_n(rounds, || {
            let (r, _, _) = sess_tiered.query(kive_core::Request::InspectFact {
                symbol: "session.TTL_SECONDS",
            });
            assert!(matches!(
                r,
                kive_core::Response::Verified {
                    value: kive_core::FactValue::Int(1800),
                    ..
                }
            ));
        });
        println!(
            "  => TIERS assign={assign:4} | fresh={fresh_us:7.1}us | pers_cli={pers_us:7.1}us | pers_reused={pers_reused_us:7.1}us | mem_L1={mem_us:6.1}us | tiered={tiered_us:6.1}us"
        );

        let canon_us = time_n(rounds, || {
            let _ = root.canonicalize().unwrap();
        });
        let validate_db_us = time_n(rounds, || {
            let _ = kive_core::validate_cache_path(&root, &db).unwrap();
        });
        let src_bytes = fs::read(root.join("settings.py")).unwrap();
        let blake_us = time_n(rounds, || {
            let _ = blake3::hash(&src_bytes);
        });
        let read_us = time_n(rounds, || {
            let _ = fs::read(root.join("settings.py")).unwrap();
        });
        let scan_us = time_n(rounds, || {
            let mut v: Vec<String> = fs::read_dir(&root)
                .unwrap()
                .map(|e| e.unwrap().file_name().into_string().unwrap())
                .collect();
            v.sort_unstable();
        });
        let mut conn = rusqlite::Connection::open(&db).unwrap();
        conn.execute_batch(
            "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
        )
        .unwrap();
        let raw_blob: Vec<u8> = conn
            .query_row(
                "SELECT analysis FROM files WHERE module='settings' LIMIT 1",
                [],
                |r| r.get(0),
            )
            .unwrap();
        let sql_select_us = time_n(rounds, || {
            let _b: Vec<u8> = conn
                .query_row(
                    "SELECT analysis FROM files WHERE module='settings' LIMIT 1",
                    [],
                    |r| r.get(0),
                )
                .unwrap();
        });
        let json_decode_us = time_n(rounds, || {
            let _: serde_json::Value = serde_json::from_slice(&raw_blob).unwrap();
        });
        let imm_tx_noop_us = time_n(rounds, || {
            let tx = conn
                .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
                .unwrap();
            let _: i64 = tx
                .query_row("PRAGMA application_id", [], |r| r.get(0))
                .unwrap();
            tx.execute(
                "INSERT OR IGNORE INTO scopes(workspace,branch,verifier) VALUES('w','b','v')",
                [],
            )
            .unwrap();
            tx.commit().unwrap();
        });
        let def_tx_read_us = time_n(rounds, || {
            let tx = conn
                .transaction_with_behavior(rusqlite::TransactionBehavior::Deferred)
                .unwrap();
            let _: i64 = tx
                .query_row("PRAGMA application_id", [], |r| r.get(0))
                .unwrap();
            let _b: Vec<u8> = tx
                .query_row(
                    "SELECT analysis FROM files WHERE module='settings' LIMIT 1",
                    [],
                    |r| r.get(0),
                )
                .unwrap();
        });
        let open_conn_us = time_n(rounds, || {
            let c = rusqlite::Connection::open_with_flags(
                &db,
                rusqlite::OpenFlags::SQLITE_OPEN_READ_WRITE
                    | rusqlite::OpenFlags::SQLITE_OPEN_NOFOLLOW,
            )
            .unwrap();
            c.busy_timeout(std::time::Duration::from_secs(10)).unwrap();
            c.execute_batch(
                "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
            )
            .unwrap();
        });
        let mut map = BTreeMap::new();
        map.insert("settings".to_string(), raw_blob.len());
        println!(
            "assign={assign:4} blob={:6}B | fresh={fresh_us:7.1}us pers={pers_us:7.1}us | \
             canon={canon_us:5.1}us val_db={validate_db_us:5.1}us open={open_conn_us:5.1}us \
             imm_tx={imm_tx_noop_us:5.1}us def_tx={def_tx_read_us:5.1}us sql_sel={sql_select_us:5.1}us \
             json_dec={json_decode_us:6.1}us scan={scan_us:5.1}us read={read_us:5.1}us blake={blake_us:5.1}us",
            raw_blob.len()
        );
    }
}
