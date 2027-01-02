# KIVE roadmap

| Milestone | Scope | Status |
|---|---|---|
| M0 | Pre-migration proof of concept / 144-transition finite model | Historical (source absent) |
| M1–M2 | Read Engine, fresh verifier, SQLite persistence & selective revalidation | Complete & published |
| M3 + Audit | Read-only stdio MCP server & security/identity/link repairs | Complete & merged (PR #1) |
| M4 | Opt-in dependency-scoped fact reads (`--scoped`) | Complete & merged (PR #1) |
| M4.1 | Experimental adaptive execution selector (`--strategy auto`) | Experimental opt-in (negative held-out) |
| M4.2 | Concurrency stabilization, strict schemas, `--compact`, cross-platform CI | Complete & merged (PR #1) |
| M4.3 + Review `699b6b1` | `--minimal` MCP, L1 memory, L2 opts, `tiered`, 128-bit refs, grading fixes | Complete & merged (PR #2) |
| M5 | Offline mock harness ([benchmarks/m5/](benchmarks/m5/README.md)) & Ollama pilot ([m5-ollama-pilot](docs/benchmarks/m5-ollama-pilot/REPORT.md)) | Complete |
| M5.1 | 8-arm free-form pilot & `5,992`-row engine sweep ([m5.1-results.md](docs/benchmarks/m5.1-results.md)) | Initial evaluation complete |
| M5.2 | Focused `200L` break-even & KV cache discovery ([m5.2-results.md](docs/benchmarks/m5.2-results.md)) | Initial evaluation complete |
| M5.3 | Model-facing context optimization ([m5.3-architecture.md](docs/m5.3-architecture.md) · [m5.3-results.md](docs/benchmarks/m5.3-results.md)) | Historical evaluation archived |
| M5.3.1 | [Identifier safety, measurement repair, attribution](docs/benchmarks/m5.3.1/README.md) | Merged (PR #3) |
| M5.3.2 | [Persistence overhead investigation & optimization](docs/benchmarks/m5.3.2/README.md) | Merged (PR #4, `25889cc`; engine-level only) |
| M5.4 | [Live 3B eval & real-world gap audit](docs/benchmarks/m5.4/README.md) · [protocol](docs/m5.4-protocol.md) | Merged (PR #5, `076d457`) |
| M5.5 | [`KI-21` security, `python-flat-v4`, `KI-22` harness](docs/m5.5-capability-expansion.md) · [8-repo eval](docs/benchmarks/m5.5/README.md) | Merged (PR #6, `3e50d83`) |
| M5.6 | [Selective symbol verification (`python-flat-v5`), `sensitive.rs` audit, live-eval prep](docs/m5.6-selective-verification.md) · [8-repo eval](docs/benchmarks/m5.6/README.md) | Complete locally on `m5.6-selective-verification` (**unpushed/unmerged**, awaiting review) |
| M6 | Reliability, crash recovery, Windows handle lifecycle, concurrency & scaling | Planned |
| M7 | Research evaluation and publication preparation | Planned |

See [docs/HANDOVER.md](docs/HANDOVER.md), [docs/RESEARCH_HISTORY.md](docs/RESEARCH_HISTORY.md), [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md), and [docs/benchmarks/README.md](docs/benchmarks/README.md).
