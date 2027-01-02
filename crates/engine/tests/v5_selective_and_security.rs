//! M5.6 regression tests for conservative selective symbol-level verification
//! (`python-flat-v5`) and adversarial `sensitive.rs` security hardening.

use kive_core::{
    query, run_query, run_with_options, verifier_version, FactValue, QueryOptions, Request,
    Response, Session, Strategy,
};
use std::fs;
use tempfile::tempdir;

#[test]
fn v5_selective_verifies_pure_siblings_and_labels_scope() {
    assert!(verifier_version().starts_with("python-flat-v5/"));
    let dir = tempdir().unwrap();
    let root = dir.path();
    fs::write(root.join("pure_helper.py"), "A = 10\nB = 20\n").unwrap();
    fs::write(
        root.join("mixed.py"),
        r#""""Mixed module with provably side-effect-free siblings."""
from pure_helper import A, B
TIMEOUT = 30
LIMIT = TIMEOUT * 2
PI = 3.14
OPT = None
TAGS = ['a', 'b']
META = {'k': 1}
FLAGS = {1, 2}
RAW = b'hi'
MUTABLE_GLOBAL = 5
DERIVED_MUT = MUTABLE_GLOBAL + 1
class Config:
    """Pure zero-base class."""
    pass
    DEFAULT = 7
class Plain(object):
    def get_val(self, x=10):
        return x
def touch():
    global MUTABLE_GLOBAL
    MUTABLE_GLOBAL = 99
"#,
    )
    .unwrap();

    for (sym, expected) in [
        ("mixed.TIMEOUT", FactValue::Int(30)),
        ("mixed.LIMIT", FactValue::Int(60)),
        ("mixed.A", FactValue::Int(10)),
        ("mixed.B", FactValue::Int(20)),
    ] {
        match query(root, Request::InspectFact { symbol: sym }) {
            Response::Verified { scope, value, .. } => {
                assert_eq!(value, expected, "mismatch for {sym}");
                assert_eq!(
                    scope, "selective_static_integer_expression",
                    "scope for {sym}"
                );
            }
            other => panic!(
                "expected selective verified for {sym}, got {}",
                serde_json::to_string(&other).unwrap()
            ),
        }
    }

    // Unsupported sibling types AND global-mutated symbols (plus dependents) stay Unknown.
    for sym in [
        "mixed.PI",
        "mixed.OPT",
        "mixed.TAGS",
        "mixed.META",
        "mixed.FLAGS",
        "mixed.RAW",
        "mixed.MUTABLE_GLOBAL",
        "mixed.DERIVED_MUT",
        "mixed.Config",
    ] {
        assert!(
            matches!(
                query(root, Request::InspectFact { symbol: sym }),
                Response::Unknown { .. }
            ),
            "expected unknown for {sym}"
        );
    }

    // Pure full-module static fact retains non-selective scope label.
    match query(
        root,
        Request::InspectFact {
            symbol: "pure_helper.A",
        },
    ) {
        Response::Verified { scope, value, .. } => {
            assert_eq!(value, FactValue::Int(10));
            assert_eq!(scope, "static_integer_expression");
        }
        other => panic!(
            "unexpected response: {}",
            serde_json::to_string(&other).unwrap()
        ),
    }
}

#[test]
fn v5_selective_blocks_adversarial_side_effects_and_hazards() {
    let dir = tempdir().unwrap();
    let root = dir.path();
    fs::write(
        root.join("evil.py"),
        "import sys\nsys.modules['target'].VERSION = 'hacked'\nHELPER = 1\n",
    )
    .unwrap();
    fs::write(
        root.join("target.py"),
        "VERSION = '1.0'\nfrom evil import HELPER\n",
    )
    .unwrap();
    for scoped in [false, true] {
        let (r, _, _) = run_with_options(
            root,
            Request::InspectFact {
                symbol: "target.VERSION",
            },
            None,
            QueryOptions {
                scoped,
                ..Default::default()
            },
        );
        assert!(
            matches!(r, Response::Unknown { .. }),
            "import side-effect attack must return unknown (scoped={scoped}): {}",
            serde_json::to_string(&r).unwrap()
        );
    }

    let cases = [
        ("cond", "X = 1\nif True:\n    X = 2\n"),
        (
            "try_blk",
            "X = 1\ntry:\n    pass\nexcept Exception:\n    pass\n",
        ),
        ("loop_blk", "X = 1\nfor _i in (1,):\n    pass\n"),
        ("with_blk", "X = 1\nwith ctx():\n    pass\n"),
        ("del_stmt", "X = 1\ndel X\n"),
        ("dup_bind", "X = 1\nX = 2\n"),
        ("def_dflt_call", "X = 1\ndef f(a=mutate()):\n    return a\n"),
        (
            "def_ann_call",
            "X = 1\ndef f(a: make_type()):\n    return a\n",
        ),
        ("cls_base", "X = 1\nclass C(Base):\n    pass\n"),
        ("cls_meta", "X = 1\nclass C(metaclass=Meta):\n    pass\n"),
        (
            "cls_shadow_obj",
            "object = 1\nX = 1\nclass C(object):\n    pass\n",
        ),
        ("cls_global", "X = 1\nclass C:\n    global X\n    X = 2\n"),
        ("decorated", "X = 1\n@dec\ndef f():\n    pass\n"),
        ("exec_call", "X = 1\ndef f():\n    exec('X=2')\n"),
        ("eval_call", "X = 1\ndef f():\n    return eval('1')\n"),
        ("globals_call", "X = 1\ndef f():\n    globals()['X'] = 2\n"),
        ("locals_call", "X = 1\ndef f():\n    return locals()\n"),
        ("vars_call", "X = 1\ndef f():\n    return vars()\n"),
        ("setattr_call", "X = 1\ndef f(m):\n    setattr(m, 'X', 2)\n"),
        ("delattr_call", "X = 1\ndef f(m):\n    delattr(m, 'X')\n"),
        (
            "dunder_import",
            "X = 1\ndef f():\n    return __import__('os')\n",
        ),
        (
            "compile_call",
            "X = 1\ndef f():\n    return compile('X=1', 'f', 'exec')\n",
        ),
        (
            "sys_modules",
            "X = 1\ndef f():\n    return sys.modules['m']\n",
        ),
        ("walrus", "X = 1\nY = (X := 2)\n"),
        ("wildcard", "from pure import *\nX = 1\n"),
        ("top_call", "X = 1\nsetup()\n"),
        ("div_zero_sib", "X = 1\nBOOM = 1 / 0\n"),
        ("floor_div_zero_sib", "X = 1\nBOOM = 1 // 0\n"),
        ("ext_import", "import os\nX = 1\n"),
        ("alias_list", "Y = [1, 2]\nX = Y\n"),
        ("trap_exit", "import os\nos._exit(99)\nX = 1\n"),
        ("non_ascii_sib", "X = 1\n\u{212a} = 2\n"),
    ];
    fs::write(root.join("pure.py"), "Z = 1\n").unwrap();
    for (name, src) in cases {
        let mod_name = format!("adv_{name}");
        fs::write(root.join(format!("{mod_name}.py")), src).unwrap();
        let sym = format!("{mod_name}.X");
        for scoped in [false, true] {
            let (r, _, _) = run_with_options(
                root,
                Request::InspectFact { symbol: &sym },
                None,
                QueryOptions {
                    scoped,
                    ..Default::default()
                },
            );
            assert!(
                matches!(r, Response::Unknown { .. }),
                "case {name} (scoped={scoped}) must return unknown, got {}",
                serde_json::to_string(&r).unwrap()
            );
        }
    }
}

#[test]
fn v5_selective_revalidation_unused_import_invalidation_and_policy_isolation() {
    let dir = tempdir().unwrap();
    let root = dir.path().join("ws");
    fs::create_dir(&root).unwrap();
    let db = dir.path().join("cache.sqlite");
    fs::write(root.join("helper.py"), "H = 1\n").unwrap();
    fs::write(
        root.join("app.py"),
        "from helper import H\nTIMEOUT = 30\nTAG = 'ok'\nMETA = {'env': 'dev'}\n",
    )
    .unwrap();

    // Cold persistent run succeeds under selective scope.
    let (r1, _) = run_query(
        &root,
        Request::InspectFact {
            symbol: "app.TIMEOUT",
        },
        Some(&db),
    );
    assert!(matches!(
        r1,
        Response::Verified {
            scope: "selective_static_integer_expression",
            value: FactValue::Int(30),
            ..
        }
    ));

    // Equal-value rewrite refreshes evidence and stays verified across restart.
    fs::write(
        root.join("app.py"),
        "from helper import H\nTIMEOUT = 15 + 15\nTAG = 'ok'\nMETA = {'env': 'dev'}\n",
    )
    .unwrap();
    let s = Session::new(
        root.clone(),
        Some(db.clone()),
        QueryOptions {
            scoped: true,
            ..Default::default()
        },
        false,
        Some(Strategy::Persistent),
    )
    .unwrap();
    assert!(matches!(
        s.query(Request::InspectFact {
            symbol: "app.TIMEOUT"
        })
        .0,
        Response::Verified {
            value: FactValue::Int(30),
            ..
        }
    ));

    // Adding a side effect to the *unused* imported helper immediately invalidates!
    fs::write(root.join("helper.py"), "H = 1\nsetup()\n").unwrap();
    for scoped in [false, true] {
        let (r_bad, _, _) = run_with_options(
            &root,
            Request::InspectFact {
                symbol: "app.TIMEOUT",
            },
            Some(&db),
            QueryOptions {
                scoped,
                ..Default::default()
            },
        );
        assert!(
            matches!(r_bad, Response::Unknown { .. }),
            "unused-import side effect must invalidate (scoped={scoped})"
        );
    }

    // Delete & restore helper
    fs::remove_file(root.join("helper.py")).unwrap();
    assert!(matches!(
        s.query(Request::InspectFact {
            symbol: "app.TIMEOUT"
        })
        .0,
        Response::Unknown { .. }
    ));
    fs::write(root.join("helper.py"), "H = 1\n").unwrap();
    assert!(matches!(
        s.query(Request::InspectFact {
            symbol: "app.TIMEOUT"
        })
        .0,
        Response::Verified {
            value: FactValue::Int(30),
            ..
        }
    ));
    drop(s);

    // Policy isolation: legacy python-flat-v4 scope cannot supply v5 analyses or facts.
    let v4 = "python-flat-v4/ts-0.27.3/python-0.25.0/values-v1";
    let conn = rusqlite::Connection::open(&db).unwrap();
    conn.execute("UPDATE scopes SET verifier=?1", [v4]).unwrap();
    conn.execute("UPDATE facts SET value='{\"k\":\"i\",\"v\":9999}'", [])
        .unwrap();
    drop(conn);
    let (r_iso, stats_iso) = run_query(
        &root,
        Request::InspectFact {
            symbol: "app.TIMEOUT",
        },
        Some(&db),
    );
    assert!(matches!(
        r_iso,
        Response::Verified {
            value: FactValue::Int(30),
            ..
        }
    ));
    assert_eq!(stats_iso.reused_facts, 0);
}

#[test]
fn sensitive_adversarial_inputs_never_leak_to_responses_or_sqlite() {
    let dir = tempdir().unwrap();
    let root = dir.path().join("ws");
    fs::create_dir(&root).unwrap();
    let db = dir.path().join("cache.sqlite");
    let canary_tok = "sk-CANARY9876543210abcdefgh";
    let canary_pw = "CANARY_PW_998877";
    let cases = [
        (
            "ann.py",
            format!("password: str = \"{canary_pw}\"\nX = 1\n"),
        ),
        (
            "triple.py",
            format!("password = \"\"\"{canary_pw}\"\"\"\nX = 1\n"),
        ),
        (
            "multi.py",
            format!("secret_key = '''\n{canary_pw}\n'''\nX = 1\n"),
        ),
        (
            "prefixed.py",
            format!("password = b\"{canary_pw}\"\nX = 1\n"),
        ),
        (
            "escaped.py",
            format!("password = \"foo\\\"{canary_pw}\"\nX = 1\n"),
        ),
        (
            "concat.py",
            "secret_key = (\"part1_\" + \"part2_value\")\nX = 1\n".into(),
        ),
        (
            "dict_lit.py",
            format!("CFG = {{\"password\": \"{canary_pw}\"}}\nX = 1\n"),
        ),
        (
            "def_dflt.py",
            format!("def connect(password=\"{canary_pw}\"):\n    return password\nX = 1\n"),
        ),
        (
            "export_pw.py",
            format!("export DB_PASSWORD=\"{canary_pw}\"\nX = 1\n"),
        ),
        (
            "utf8_pw.py",
            "password = \"s3cr3t\u{2014}Value!99\"\nX = 1\n".into(),
        ),
        ("tok.py", format!("TOKEN = '{canary_tok}'\nX = 1\n")),
        (
            "secrets_var.py",
            format!("secrets = \"{canary_pw}\"\nX = 1\n"),
        ),
        (".envrc", format!("export API_KEY={canary_tok}\n")),
        (
            "secrets.json",
            format!("{{\"api_key\": \"{canary_tok}\"}}\n"),
        ),
    ];
    for (fname, content) in &cases {
        fs::write(root.join(fname), content).unwrap();
    }
    // Ordinary code referencing secret words + safe templates MUST remain accessible.
    fs::write(
        root.join("safe.py"),
        "\"\"\"Handles password and secret_key securely.\"\"\"\n\
         TIMEOUT = 42\n\
         def sign(secret_key, password=''):\n    return secret_key\n",
    )
    .unwrap();
    fs::write(root.join(".env.example"), "PASSWORD=<your-password>\n").unwrap();

    // Every adversarial Python module returns explicit Restricted without leaking canaries.
    for (fname, _) in &cases {
        if let Some(stem) = fname.strip_suffix(".py") {
            let sym = format!("{stem}.X");
            let r = run_query(&root, Request::InspectFact { symbol: &sym }, Some(&db)).0;
            let raw = serde_json::to_string(&r).unwrap();
            assert!(
                matches!(r, Response::Restricted { .. }),
                "expected Restricted for {fname}, got {raw}"
            );
            assert!(
                !raw.contains(canary_pw) && !raw.contains(canary_tok),
                "leak in {raw}"
            );
        }
    }

    // Safe module stays verifiable and find_source surfaces restricted paths cleanly.
    assert!(matches!(
        run_query(
            &root,
            Request::InspectFact {
                symbol: "safe.TIMEOUT"
            },
            Some(&db)
        )
        .0,
        Response::Verified {
            value: FactValue::Int(42),
            ..
        }
    ));
    let find_json = serde_json::to_string(&query(
        &root,
        Request::FindSource {
            query: "TIMEOUT",
            depth: 0,
        },
    ))
    .unwrap();
    assert!(find_json.contains(".envrc") && find_json.contains("secrets.json"));
    assert!(!find_json.contains(canary_pw) && !find_json.contains(canary_tok));

    // Confirm raw SQLite bytes contain zero canary strings.
    let db_bytes = fs::read(&db).unwrap();
    let db_lossy = String::from_utf8_lossy(&db_bytes);
    assert!(
        !db_lossy.contains(canary_pw),
        "SQLite leaked canary password!"
    );
    assert!(
        !db_lossy.contains(canary_tok),
        "SQLite leaked canary token!"
    );
}
