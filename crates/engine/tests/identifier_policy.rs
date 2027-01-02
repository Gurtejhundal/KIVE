use kive_core::{QueryOptions, Request, Response, Session, Strategy};
use std::fs;

#[test]
fn identifier_admission_is_consistent_through_edits_and_restarts() {
    for scoped in [false, true] {
        for strategy in [
            Strategy::Fresh,
            Strategy::Persistent,
            Strategy::Memory,
            Strategy::Tiered,
            Strategy::Auto,
        ] {
            let tmp = tempfile::tempdir().unwrap();
            let root = tmp.path().join("src");
            fs::create_dir(&root).unwrap();
            let session = || {
                Session::new(
                    root.clone(),
                    Some(tmp.path().join("facts.db")),
                    QueryOptions {
                        scoped,
                        ..Default::default()
                    },
                    false,
                    Some(strategy),
                )
                .unwrap()
            };
            let query = |s: &Session| s.query(Request::InspectFact { symbol: "x.V" }).0;
            let write = |src: &str| fs::write(root.join("x.py"), src).unwrap();
            fs::write(root.join("rates.py"), "M = 45\n").unwrap();
            fs::write(root.join("unrelated.py"), "π = 3\n").unwrap();
            write("# K\nLABEL = 'π'\nK = 30\nV = K * 60\n");
            let s = session();
            for _ in 0..3 {
                assert!(matches!(
                    query(&s),
                    Response::Verified {
                        value: kive_core::FactValue::Int(1800),
                        ..
                    }
                ));
            }
            for src in [
                "K = 30\nK = 45\nV = K * 60\n",
                "K = 30\nfrom rates import M as K\nV = K * 60\n",
                "K = 30\nfrom rates import Ｍ as K2\nV = K * 60\n",
                "from ｒates import M\nV = M * 60\n",
                "K = 45\nV = K * 60\n",
                "K = 30\nV = K * 60\n",
                "K = 30\nＫ = 30\nV = K * 60\n",
                "__debug__ = 30\nV = __debug__ * 60\n",
            ] {
                write(src);
                assert!(
                    matches!(query(&s), Response::Unknown { .. }),
                    "{strategy:?} scoped={scoped}: {src}"
                );
            }
            write("from rates import M as K\nV = K * 60\n");
            assert!(matches!(
                query(&s),
                Response::Verified {
                    value: kive_core::FactValue::Int(2700),
                    ..
                }
            ));
            fs::write(root.join("rates.py"), "M = 45\nＭ = 10\n").unwrap();
            assert!(matches!(query(&s), Response::Unknown { .. }));
            drop(s);
            assert!(matches!(query(&session()), Response::Unknown { .. }));
        }
    }
}

#[test]
fn legacy_policy_cannot_supply_l2_analyses_or_facts() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("src");
    let db = tmp.path().join("kive.db");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("x.py"), "V = 1 + 2\n").unwrap();
    let query = |strategy| {
        Session::new(
            root.clone(),
            Some(db.clone()),
            QueryOptions::default(),
            false,
            Some(strategy),
        )
        .unwrap()
        .query(Request::InspectFact { symbol: "x.V" })
    };
    assert!(matches!(
        query(Strategy::Persistent).0,
        Response::Verified {
            value: kive_core::FactValue::Int(3),
            ..
        }
    ));
    let legacy = "python-flat-v2/ts-0.27.3/python-0.25.0/i64-v1";
    assert_ne!(kive_core::verifier_version(), legacy);
    let conn = rusqlite::Connection::open(&db).unwrap();
    conn.execute("UPDATE scopes SET verifier=?1", [legacy])
        .unwrap();
    conn.execute("UPDATE facts SET value=1800", []).unwrap();
    drop(conn);
    for mode in [Strategy::Tiered, Strategy::Persistent] {
        let (r, stats, _) = query(mode);
        assert!(matches!(
            r,
            Response::Verified {
                value: kive_core::FactValue::Int(3),
                ..
            }
        ));
        assert_eq!((stats.parses, stats.reused_facts), (1, 0));
    }
    assert_eq!(query(Strategy::Persistent).1.reused_facts, 1);
    let conn = rusqlite::Connection::open(&db).unwrap();
    assert_eq!(
        conn.query_row("SELECT count(*) FROM scopes", [], |r| r.get::<_, i64>(0))
            .unwrap(),
        2
    );
}
