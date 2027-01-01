# Working on KIVE

Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) and [STATUS.md](STATUS.md) before implementing changes. Inspect the working tree, staged changes and remotes. Keep edits in the official KIVE checkout. Preserve ongoing work and respect milestone boundaries.

- Use stable Rust. Treat target repositories as untrusted read-only data. Never run or import target code. Keep credentials, excluded paths and cache files out of responses and commits.
- Preserve the fresh mode, scoped verifier, exact source spans and version isolation. Refresh evidence even when arithmetic is reused. Return Unknown when the proof fails.
- Update the verification policy identifier when incompatible parser or verifier changes land. Consider schema compatibility separately.
- Run the locked checks in [CONTRIBUTING.md](CONTRIBUTING.md). Record measured counters, seed, platform and failures. Preserve earlier results separately.
- Update status, decisions and attribution with changes. Never publish without explicit authorization.
- Before changing M4, read [the consistency model](docs/m4-consistency-model.md). Preserve the default full policy, exact-name and negative lookups, hard-link checks and independent final observation. Never infer freshness from metadata, silence or HEAD.
- Exercise [the MCP validation clients](tests/mcp/README.md) and follow [the release measurement procedure](docs/benchmarks/m4-results.md). Write new runs under target. Keep raw data separate from summaries.
- M4.1 strategy decisions must preserve [scope and storage contracts](docs/m4.1-consistency-model.md). Keep old CLI and MCP behavior without strategy flags. Never pass selection hints into proof decisions. Recompute retrospective comparisons only from completed measurements. Follow the [validation commands](docs/benchmarks/m4.1-results.md) and use a new output directory.
- For full onboarding, milestone history, audit findings and the M5 plan, see [docs/handover.md](docs/handover.md), [docs/decisions/takeover-audit-2027-01-01.md](docs/decisions/takeover-audit-2027-01-01.md) and [docs/m5-plan.md](docs/m5-plan.md).
