# KIVE project context

KIVE means Knowledge Indexing and Verification Engine. The Rust CLI executable is `kive` and the read-only stdio MCP server is `kive-mcp`. Our working principle is to minimize unnecessary computation and model-facing context overhead while making every verified answer traceable to authoritative source.

[Gurtejhundal/KIVE](https://github.com/Gurtejhundal/KIVE) owns engineering work. The [informational repository](https://github.com/Gurtejhundal/we-will-name-it) owns the public site, presentation and recruitment. Keep their histories, remotes and workflows independent.

## Primary onboarding

Start with [docs/HANDOVER.md](docs/HANDOVER.md), [docs/RESEARCH_HISTORY.md](docs/RESEARCH_HISTORY.md), [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md), and [docs/benchmarks/README.md](docs/benchmarks/README.md).

## Current implementation (through M5.3)

- `crates/contracts` (`kive-contracts`): dependency-free shared contracts.
- `crates/engine` (`kive-core`): Tree-sitter Python reader, bounded search, deterministic flat static integer verifier, bundled SQLite store (`APPLICATION_ID = 0x4b453032`, verifier policy `python-flat-v2/ts-0.27.3/python-0.25.0/i64-v1`), BLAKE3 digests, opt-in `--scoped` closure reads (M4), experimental `--strategy auto` (M4.1), bounded L1 `MemoryCache`, safe L2 optimizations, and `Strategy::Memory`/`Tiered` (M4.3).
- `crates/cli` (`kive-cli`): Clap CLI (`find-source`, `inspect-fact`, `cache-reset`).
- `crates/mcp` (`kive-mcp`): read-only stdio MCP server (`rmcp 3.17.1`, Tokio, Schemars) with 8-permit query gate, plan-bound SQLite writer permits (M4.2), payload-scoped `max_bytes`, opt-in `--compact` (M4.2), opt-in `--minimal` (`kive`, `op=f|s|e|p|a`, optional inline `e: true`, M4.3), and opt-in `--evidence-mode compact|compact-source` with `<8 base62>-<seq>` session/workspace-bound handles and live-revalidated `op="a"` full BLAKE3 audit recovery (M5.3). Default full scan, fresh mode, 3-tool MCP, and `--evidence-mode full` are unchanged.

Windows persistence hashes the OS process token SID (`\0windows-token-sid-v1\0`); Unix hashes `geteuid()`. Inputs, caches, and SQLite sidecars reject symlinks, Windows reparse points, and multiple hard links. Value reuse is separated from live evidence validation. Target Python code is never executed or imported.

## Research and boundaries

Working paper: *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*. A pre-migration finite Python model examined 144 transitions (source absent). Theory, that model, deterministic Rust replays, offline mock harnesses, local `1.5B` Ollama pilots, and future frontier-model / real-repository trials are distinct evidence streams.

In M5.3 controlled 200-line Python evaluation (`qwen2.5-coder:1.5b` Q4_K_M, `num_ctx=8192`, `n=5/arm`, `0` stale), opt-in compact mode beat a fair digest-free `locate_symbol` baseline (`-52.4%` logical / `-47.5%` uncached prompt tokens, `-26.3%` mean E2E latency), while unconstrained `autonomous_freeform` scored `0/4` on every arm ([m5.3-results.md](docs/benchmarks/m5.3-results.md)). Stronger models, real open-source Python repositories, and billed provider costs remain open (M5.4).

Phase 1 is KIVE. Future Phase 2 (AI-native filesystem) and Phase 3 (file manager) are out of scope. See [ROADMAP.md](ROADMAP.md) and [STATUS.md](STATUS.md).
