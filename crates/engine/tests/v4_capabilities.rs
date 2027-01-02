//! Comprehensive M5.5 regression tests for `python-flat-v4` and `KI-21`.

use kive_core::{query, run_query, verifier_version, FactValue, QueryOptions, Request, Response};
use std::fs;
use tempfile::tempdir;

#[test]
fn v4_policy_literals_docstrings_types_and_tuples() {
    assert!(verifier_version().starts_with("python-flat-v4/"));
    let dir = tempdir().unwrap();
    let root = dir.path();
    fs::write(
        root.join("cfg.py"),
        "\"\"\"Module docstring allowed in v4.\"\"\"\n\
         BUILD = 0x023402\n\
         MASK = 0b1010_0101\n\
         OCTAL = 0o755\n\
         NEG = -10\n\
         INV = ~0\n\
         FDIV = -7 // 2\n\
         FMOD = -7 % 2\n\
         SH = 1 << 5\n\
         FLAG = True\n\
         OFF = False\n\
         VER = \"1.2.5\"\n\
         LABEL = \"v\" + VER\n\
         PAIR = (BUILD, FLAG, VER)\n\
         MAX_CONNS: int = 16 * 2\n\
         def helper(secret_key, password=''):\n    return secret_key\n",
    )
    .unwrap();

    for (sym, expected) in [
        ("cfg.BUILD", FactValue::Int(0x023402)),
        ("cfg.MASK", FactValue::Int(0b1010_0101)),
        ("cfg.OCTAL", FactValue::Int(0o755)),
        ("cfg.NEG", FactValue::Int(-10)),
        ("cfg.INV", FactValue::Int(-1)),
        ("cfg.FDIV", FactValue::Int(-4)),
        ("cfg.FMOD", FactValue::Int(1)),
        ("cfg.SH", FactValue::Int(32)),
        ("cfg.FLAG", FactValue::Bool(true)),
        ("cfg.OFF", FactValue::Bool(false)),
        ("cfg.VER", FactValue::Str("1.2.5".into())),
        ("cfg.LABEL", FactValue::Str("v1.2.5".into())),
        ("cfg.MAX_CONNS", FactValue::Int(32)),
        (
            "cfg.PAIR",
            FactValue::Tuple(vec![
                FactValue::Int(0x023402),
                FactValue::Bool(true),
                FactValue::Str("1.2.5".into()),
            ]),
        ),
    ] {
        match query(root, Request::InspectFact { symbol: sym }) {
            Response::Verified { value, .. } => assert_eq!(value, expected, "mismatch for {sym}"),
            other => panic!(
                "expected verified for {sym}, got {}",
                serde_json::to_string(&other).unwrap()
            ),
        }
    }

    // Strict type separation: booleans never coerce to integers, mutable lists stay rejected.
    fs::write(
        root.join("bad.py"),
        "BAD_BOOL = True + 1\nBAD_STR = \"1\" * 3\nBAD_LIST = [1, 2]\n",
    )
    .unwrap();
    for sym in ["bad.BAD_BOOL", "bad.BAD_STR", "bad.BAD_LIST"] {
        assert!(matches!(
            query(root, Request::InspectFact { symbol: sym }),
            Response::Unknown { .. }
        ));
    }

    // Class bodies execute at import time: conservatively reject sibling verification.
    fs::write(
        root.join("cls.py"),
        "X = 1\nclass Sneaky:\n    global X\n    X = 99\n",
    )
    .unwrap();
    assert!(matches!(
        query(root, Request::InspectFact { symbol: "cls.X" }),
        Response::Unknown { .. }
    ));
}

#[test]
fn v4_src_package_relative_imports_persistence_and_rewrites() {
    let dir = tempdir().unwrap();
    let root = dir.path().join("ws");
    let pkg = root.join("src").join("demo");
    let sub = pkg.join("sub");
    fs::create_dir_all(&sub).unwrap();
    let db = dir.path().join("cache.sqlite");

    fs::write(pkg.join("__init__.py"), "BASE = 0x1e\n").unwrap();
    fs::write(
        pkg.join("cfg.py"),
        "from . import BASE\nSCALE = 60\nTTL = BASE * SCALE\n",
    )
    .unwrap();
    fs::write(
        sub.join("eff.py"),
        "from ..cfg import TTL\nEFFECTIVE = TTL + 10\n",
    )
    .unwrap();
    fs::write(sub.join("esc.py"), "from ...outside import X\nY = X\n").unwrap();

    // Cold run with persistence
    let (r1, s1) = run_query(
        &root,
        Request::InspectFact {
            symbol: "demo.sub.eff.EFFECTIVE",
        },
        Some(&db),
    );
    match r1 {
        Response::Verified {
            value, evidence, ..
        } => {
            assert_eq!(value, FactValue::Int(1810));
            assert_eq!(evidence[0].location.relative_path, "src/demo/__init__.py");
            assert_eq!(evidence[1].location.relative_path, "src/demo/cfg.py");
            assert_eq!(
                evidence.last().unwrap().location.relative_path,
                "src/demo/sub/eff.py"
            );
        }
        other => panic!(
            "expected verified, got {}",
            serde_json::to_string(&other).unwrap()
        ),
    }
    assert_eq!(s1.parses, 4);

    // Warm cross-session reuse (scoped mode!)
    let (r2, s2, _) = kive_core::run_with_options(
        &root,
        Request::InspectFact {
            symbol: "demo.sub.eff.EFFECTIVE",
        },
        Some(&db),
        QueryOptions {
            scoped: true,
            ..Default::default()
        },
    );
    assert!(matches!(
        r2,
        Response::Verified {
            value: FactValue::Int(1810),
            ..
        }
    ));
    assert_eq!(s2.parses, 0);
    assert!(s2.reused_facts >= 1);

    // Equal-value rewrite (0x1e -> 30 -> 15 + 15) refreshes digest while preserving value
    fs::write(pkg.join("__init__.py"), "BASE = 15 + 15\n").unwrap();
    let (r3, s3) = run_query(
        &root,
        Request::InspectFact {
            symbol: "demo.sub.eff.EFFECTIVE",
        },
        Some(&db),
    );
    assert!(matches!(
        r3,
        Response::Verified {
            value: FactValue::Int(1810),
            ..
        }
    ));
    assert!(s3.reused_facts >= 1);

    // Delete & restore dependency
    fs::remove_file(pkg.join("cfg.py")).unwrap();
    assert!(matches!(
        run_query(
            &root,
            Request::InspectFact {
                symbol: "demo.sub.eff.EFFECTIVE",
            },
            Some(&db),
        )
        .0,
        Response::Unknown { .. }
    ));
    fs::write(
        pkg.join("cfg.py"),
        "from . import BASE\nSCALE = 60\nTTL = BASE * SCALE\n",
    )
    .unwrap();
    assert!(matches!(
        run_query(
            &root,
            Request::InspectFact {
                symbol: "demo.sub.eff.EFFECTIVE",
            },
            Some(&db),
        )
        .0,
        Response::Verified {
            value: FactValue::Int(1810),
            ..
        }
    ));

    // Relative import escaping above root must return Unknown
    assert!(matches!(
        query(
            &root,
            Request::InspectFact {
                symbol: "demo.sub.esc.Y",
            },
        ),
        Response::Unknown { .. }
    ));
}

#[test]
fn ki21_context_aware_restriction_never_leaks_or_silently_drops() {
    let dir = tempdir().unwrap();
    let root = dir.path();
    fs::write(
        root.join("signer.py"),
        "\"\"\"Signs cookies using a caller-supplied secret_key and password.\"\"\"\n\
         DEFAULT_TIMEOUT = 300\n\
         def sign(secret_key, password=''):\n    return secret_key\n",
    )
    .unwrap();
    fs::write(
        root.join("leaked.py"),
        "TOKEN = 'sk-1234567890abcdefghijklmnop'\nSAFE = 42\n",
    )
    .unwrap();
    fs::write(root.join(".env"), "DB_PASSWORD=supersecretvalue99\n").unwrap();

    // Ordinary library code mentioning secret_key / password stays verifiable & discoverable.
    assert!(matches!(
        query(
            root,
            Request::InspectFact {
                symbol: "signer.DEFAULT_TIMEOUT",
            },
        ),
        Response::Verified {
            value: FactValue::Int(300),
            ..
        }
    ));
    match query(
        root,
        Request::FindSource {
            query: "DEFAULT_TIMEOUT",
            depth: 0,
        },
    ) {
        Response::Source { excerpts, omitted } => {
            assert_eq!(excerpts.len(), 1);
            assert!(omitted
                .iter()
                .any(|o| o.contains("leaked.py") && o.contains("restricted")));
            assert!(omitted
                .iter()
                .any(|o| o.contains(".env") && o.contains("restricted")));
            assert!(!format!("{omitted:?}").contains("sk-1234567890"));
            assert!(!format!("{omitted:?}").contains("supersecretvalue99"));
        }
        other => panic!(
            "expected source with explicit omitted restrictions, got {}",
            serde_json::to_string(&other).unwrap()
        ),
    }

    // Direct query against restricted module returns explicit Restricted with zero value leak.
    match query(
        root,
        Request::InspectFact {
            symbol: "leaked.SAFE",
        },
    ) {
        Response::Restricted { path, reason } => {
            assert_eq!(path, "leaked.py");
            assert_eq!(reason, "restricted_token_prefix");
        }
        other => panic!(
            "expected explicit Restricted, got {}",
            serde_json::to_string(&other).unwrap()
        ),
    }
}
