# KIVE migration replay

## Original M2 observation

The [original M2 report](../m2.md) records the pre-migration Windows run. Seed 5368945 yielded 60 correct values and 40 correct abstentions, with zero observed mismatches or stale answers.

| Mode | Reads | Parses | Evaluated | Arithmetic | Reused |
|---|---:|---:|---:|---:|---:|
| Fresh | 980 | 490 | 180 | 70 | 0 |
| SQLite | 980 | 110 | 67 | 30 | 113 |

## Migrated KIVE workspace

Windows, Rust 1.101.0, locked dependencies, synthetic Python fixtures. Run `cargo test --locked --offline -p kive-cli --test m2 -- --nocapture` after fetching dependencies. The [harness](../../crates/cli/tests/m2.rs) starts two independent processes after each edit. It checks the complete JSON answer and independently reconstructs the expected value, source, digest and span. The initial seed query is excluded from totals.

| Mode | Reads | Parses | Evaluated | Arithmetic | Reused |
|---|---:|---:|---:|---:|---:|
| Fresh | 980 | 490 | 180 | 70 | 0 |
| SQLite | 980 | 110 | 67 | 30 | 113 |

All 100 edit pairs matched. Coverage was 60%, with 60 correct verified outcomes and zero observed stale answers. All 40 abstentions were expected. Every counter matched the previous run. Reads were identical. Parses fell by 77.6%, evaluated bindings by 62.8% and arithmetic by 57.1% in this fixture.

The Windows link test can use a junction when file symlink creation is unavailable. Unix symlink behavior requires a Unix runner. Real repository workloads, provider tokens, financial cost and latency require separate experiments. The independent finite Python model used 144 transitions and four policies. Its results are outside these tables.
