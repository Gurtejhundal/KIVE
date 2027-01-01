# KIVE M4 consistency model

## What Verified means

The claim is a static declaration in KIVE's supported flat UTF-8 Python subset. Inputs resolve to unique supported earlier bindings or explicit flat imports. Checked addition and multiplication run on signed 64-bit integers. Evaluation never invokes Python. The result says nothing about runtime monkey-patching, other modules' side effects, package import machinery, environments or unsaved editor buffers.

Given fixed bytes, the existing verifier resolves ordered operands before reusing a result. A matching operation and ordered integer inputs yield the same deterministic output under the same verifier version. A different import may produce identical values while requiring different paths and evidence. Proof reconstruction and current-byte slicing are mandatory. This argument assumes correct parsing, implementation, compatible schema, a private intact cache and collision-resistant fingerprints. Checksums detect accidental damage. They do not authenticate a malicious database. A sample with zero observed failures is not a mathematical proof of the implementation.

## Policy boundary

- Default full observation preserves the workspace-wide eligibility and parsing gates. Unrelated syntax errors, ambiguities or resource failures can still yield Unknown.
- Opt-in `--scoped` on a fact query checks all reachable declarations, including the rest of each participating module for unsafe constructs. An unrelated broken or conflicting module outside the closure can go unseen. That narrower admission policy is deliberate and covered by a regression. It makes no workspace-health claim. Use full mode when global gates matter. Benchmarks compare equal fact obligations on fixtures where those gates agree.
- Discovery uses exact directory entry names and both passes check touched paths, absent imports, exclusion rules and same-name shadows. New providers, renames, coalesced edits, deletions and offline changes are discovered without relying on events. Future support for packages or alternate search roots must account for every competing candidate before extending this optimization. Search and provenance retain full observation. Fail closed on uncertainty, exhausted limits or incompatible storage. There is no automatic downgrade from persistent errors to fresh answers.

## Observation and concurrency

Two matching observations detect many ordinary edits. Neither pass is atomic. Different files are read at different times. A write followed by a revert, edits during a file read, coordinated multi-file edits or changes after a final read can evade detection. A successful answer does **not** establish a linearization point, atomic snapshot or continuing live freshness. The evidence identifies exactly the bytes used. A stronger guarantee needs pinned immutable input or a cooperative publication or locking protocol shared by all writers.

A branch hash partitions the cache by the observed HEAD label, including detached HEAD text. Working-tree bytes, including eligible untracked files, are authoritative. A linked-worktree .git file is unsupported for persistence. Use fresh mode. Independent CLI launches and long-lived servers perform the same checks. SQLite guards cache transactions, not source writers. Unobserved cached rows may be stale even when marked clean. Provenance compares a live full observation and a database read snapshot, labels candidates and never supplies verified values. Other requests may advance the database immediately after observation.

Keep a stable approved workspace root and a separate private cache directory. Canonicalization, no-follow opens, link-count checks, exclusions and bounded input sizes reduce exposure. They are insufficient against adversarial replacement of parent directories or cache paths during checks. Do not deploy as an isolation boundary between mutually untrusted users. Treat returned snippets as untrusted input. For corruption retain the damaged cache for diagnosis and switch to a private new path or explicitly request fresh evaluation.
