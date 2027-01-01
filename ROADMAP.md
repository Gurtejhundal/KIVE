# KIVE roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Fresh Python source selection and integer verification | Complete |
| M2 | SQLite persistence and selective revalidation | Complete |
| M3 | Read-only MCP tools and local stdio client tests | [Audited locally](docs/m3-audit.md), pending review |
| M4 | Reduce filesystem reads while preserving correctness under missed events | [Opt-in implementation measured](docs/benchmarks/m4-results.md), pending review |
| M4.1 | [Adaptive execution within a fixed proof scope](docs/benchmarks/m4.1-results.md) | Experimental opt-in, local review |
| M4.2 | [Stabilization, compact MCP, concurrency and CI prep](docs/benchmarks/m4.2-results.md) | Complete (PR #1 CI green on Ubuntu/Windows/macOS) |
| M4.3 | [Minimal MCP (incl. inline `e: true`), L1 cache, L2 opts, tiered strategy, audit](docs/benchmarks/m4.3-results.md) | Audited locally (uncommitted, Windows 57/57 tests; CI pending push) |
| M5 | Real agent integration and comparative benchmarks | Conditionally ready ([budget-gated offline harness](benchmarks/m5/experiment.py); no paid API runs) |
| M6 | Concurrency, scale, crash recovery and platform coverage | Planned |
| M7 | Research evaluation and release preparation | Planned |

Review the [verification boundaries](docs/m1.md) and [measurement protocol](research/protocol.md) before widening scope.
