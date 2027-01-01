# KIVE roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Fresh Python source selection and integer verification | Complete |
| M2 | SQLite persistence and selective revalidation | Complete |
| M3 | Read-only MCP tools and local stdio client tests | [Audited](docs/m3-audit.md) and merged in PR #1 |
| M4 | Reduce filesystem reads while preserving correctness under missed events | [Opt-in implementation measured](docs/benchmarks/m4-results.md) and merged in PR #1 |
| M4.1 | [Adaptive execution within a fixed proof scope](docs/benchmarks/m4.1-results.md) | Experimental opt-in, merged in PR #1 |
| M4.2 | [Stabilization, compact MCP, concurrency and CI prep](docs/benchmarks/m4.2-results.md) | Complete (PR #1 CI green on Ubuntu/Windows/macOS) |
| M4.3 | [Minimal MCP, tiered execution and review](docs/benchmarks/review-699b6b1.md) | Restart-safe references and corrected benchmark validation. Experimental profiles remain opt-in. |
| M5 | Comparative agent benchmarks | [Offline suite](benchmarks/m5/README.md) validated. Live provider execution remains disabled in the harness. |
| M6 | Concurrency, scale, crash recovery and platform coverage | Planned |
| M7 | Research evaluation and release preparation | Planned |

Review the [verification boundaries](docs/m1.md) and [measurement protocol](research/protocol.md) before widening scope.
