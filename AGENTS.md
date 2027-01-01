# Working on KIVE

Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) and [STATUS.md](STATUS.md) before implementing changes. Inspect the working tree, staged changes and remotes. Keep edits in the official KIVE checkout. Preserve ongoing work and respect milestone boundaries.

- Use stable Rust. Treat target repositories as untrusted read-only data. Never run or import target code. Keep credentials, excluded paths and cache files out of responses and commits.
- Preserve the fresh mode, scoped verifier, exact source spans and version isolation. Refresh evidence even when arithmetic is reused. Return Unknown when the proof fails.
- Update the verification policy identifier when incompatible parser or verifier changes land. Consider schema compatibility separately.
- Run the locked checks in [CONTRIBUTING.md](CONTRIBUTING.md). Record measured counters, seed, platform and failures. Preserve earlier results separately.
- Update status, decisions and attribution with changes. Never publish without explicit authorization.
