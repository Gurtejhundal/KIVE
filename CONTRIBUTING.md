# Contributing to KIVE

Read [the project context](PROJECT_CONTEXT.md) and [status](STATUS.md). Describe the failure case or research question and the expected evidence. Keep changes focused and use synthetic fixtures that run offline. Contributions use MIT OR Apache-2.0.

From the root with stable Rust and a C compiler, run

```sh
cargo fetch --locked
cargo fmt --all -- --check
cargo build --workspace --locked --offline
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline -- --nocapture
python3 .github/check_licenses.py
```

Review new upstream package terms and native components before adding them. Update [the inventory](THIRD_PARTY.md) and license texts when changing the lockfile. The CI check validates expressions and notice entries. Human review covers attribution text and distribution obligations. Include failure logs and counts when making benchmark claims.
