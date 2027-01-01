# KIVE

**Knowledge Indexing and Verification Engine**

Read less. Understand more. Stay accurate.

KIVE is an experimental Rust infrastructure for agents that need to retrieve source, persist verified knowledge across sessions and revalidate it as a project changes. The current CLI reads **Python** and verifies a bounded set of integer declarations.

## Why the answer can change

Suppose `session.py` declares `TTL_SECONDS = MINUTES * 60`. An agent reads the file today and records 1,800 seconds. Tomorrow someone changes the imported setting to 45. The session file still matches its old fingerprint. The correct declaration now gives 2,700.

KIVE traces the import back to its source. If a comment moves the setting down one line, KIVE can keep the computed value while updating the evidence. If the import disappears, the result is `unknown`.

## Architecture

**Information → Understanding → Verified Knowledge → Reuse**

```mermaid
flowchart LR
    CLI[kive CLI] --> R[Read Engine]
    S[Python files] --> R
    R -->|bindings and spans| V[Revalidation Engine]
    V <-->|candidates and checked results| K[Knowledge Engine]
    K <--> DB[(SQLite)]
    V -->|evidence or unknown| CLI
    style V fill:#800d30,color:#fff,stroke:#800d30
```

| Engine | Responsibility |
|---|---|
| Read | Tree-sitter locates declarations and imports. The reader returns exact excerpts within a byte budget and labels possible callees as hints. |
| Knowledge | SQLite stores per-workspace fingerprints, normalized operations, spans, dependency edges and computed values. |
| Revalidation | The verifier checks current bindings and ordered input values before reusing arithmetic. It rebuilds evidence from observed source. |

A conventional search-and-read workflow leaves dependency tracing and calculation to the caller on each task. KIVE can return the relevant function or a checked declaration with its proof. The fresh path provides a baseline. The persistent path adds a local database and transaction overhead. [Architecture](docs/architecture.md) · [Decisions](docs/decisions.md)

## Install and try it

Use stable Rust with Cargo and a native C compiler. From the checkout, install the local binary and search the included fixture.

```sh
git clone https://github.com/Gurtejhundal/KIVE.git
cd KIVE
cargo install --locked --path crates/cli
kive --root fixtures/m1 find-source payment --depth 1
kive --root fixtures/m1 inspect-fact session.TTL_SECONDS
```

Expect `billing.calculate_payment` and the `rates.discount` call hint, followed by the verified value 1,800 with three evidence locations. The CLI uses Clap and Serde. JSON goes to stdout and optional counters go to stderr.

### Change a dependency

Run in a POSIX shell from the checkout or use the [PowerShell walkthrough](docs/m2.md). This example edits a temporary copy.

```sh
demo=$(mktemp -d)
cp -R fixtures/m1 "$demo/src"
inspect() {
  kive --root "$demo/src" --db "$demo/cache.sqlite" --stats inspect-fact session.TTL_SECONDS
}
inspect
inspect
echo 'MINUTES = 15 + 15' > "$demo/src/settings.py"
inspect
echo 'MINUTES = 45' > "$demo/src/settings.py"
inspect
```

The second process reuses three bindings with zero parses. The next process checks one addition and reuses the multiplication. The last process reports 2,700. Use `--fresh` to bypass the database or `cache-reset` with the same root and database to clear the current partition.

## Synthetic Rust replay

Seed 5368945 produced 60 verified answers and 40 expected abstentions. All 100 matched fresh verification and independent expectations, including current evidence. No stale answer was observed in this sample.

| Operation | Fresh | SQLite |
|---|---:|---:|
| Python file reads | 980 | 980 |
| File parses | 490 | 110 |
| Evaluated bindings | 180 | 67 |
| Arithmetic operations | 70 | 30 |
| Reused bindings | 0 | 113 |

This original full-scan comparison reads each eligible file twice. Token usage, latency and cost in real agent sessions remain unmeasured. [Reproduction report](docs/benchmarks/migration.md)

## Scoped fact queries (M4, opt-in)

M4 adds an opt-in dependency-scoped read plan for `inspect-fact` / `inspect_fact`. From this checkout run

```sh
cargo build --workspace --locked --release
target/release/kive --root fixtures/m1 --db target/demo.sqlite --scoped --stats inspect-fact session.TTL_SECONDS
```

Repeat to inspect reuse. The second call still reads `session.py` and `settings.py` twice each. An unrelated syntax error outside their dependency closure can go unseen. Omit `--scoped` for the original full validation gates. Search and provenance remain full. The same operator flag works on `kive-mcp`.

In the synthetic 100-edit release replay, scoped SQLite made 380 logical source reads versus 980 full, with 60 verified and 40 expected Unknown in each arm. Both policies enumerated the directory 200 times. Results depend on how many modules participate; a dense 10-file workload was slower with `--scoped`. [Engineering report and demo](docs/benchmarks/m4-results.md) · [Consistency model](docs/m4-consistency-model.md) · [Independent M3 audit](docs/m3-audit.md)

## Experimental adaptive execution (M4.1, opt-in)

Use `--strategy auto` to allow KIVE to choose fresh verification or optional SQLite reuse within your selected scope. Omit the flag to keep the existing behavior. `--db` alone requires persistence. A one-shot auto CLI starts fresh. An MCP server can learn from repeated successful queries. The selector never chooses the verification scope.

```sh
cargo build --workspace --release --locked
target/release/kive --root fixtures/m1 --db target/demo.sqlite --scoped --strategy auto --stats inspect-fact session.TTL_SECONDS
target/release/kive-mcp --root fixtures/m1 --db target/demo.sqlite --scoped --strategy auto --metrics
```

The last command waits for an MCP client on stdio. For a client-driven demonstration run `uv run --no-project --python 3.12 --with mcp==2.4.1 --with jsonschema==4.26.0 python tests/mcp/adaptive.py`. Use `--strategy fresh` for no SQLite access or `--strategy persistent --db PATH` for mandatory access. Do not combine `--fresh` and `--strategy`.

**Negative experimental result:** `--strategy auto` missed the held-out latency target and trailed fixed `persistent` on held-out histories. Keep fixed strategies available and treat `--strategy auto` as experimental. [M4.1 measurements](docs/benchmarks/m4.1-results.md) · [Operator guide](docs/m3.md) · [Execution model](docs/m4.1-architecture.md)

## Stabilization and compact MCP (M4.2)

M4.2 binds MCP writer-permit acquisition to the planned strategy (`Session::plan` / `Session::execute_plan`) so `auto` calls selecting `fresh` run concurrently up to the 8-query worker gate and bypass external SQLite locks, deduplicates queued `(module, name)` pairs in `scoped.rs` before checking `MAX_VISITS`, tightens `outputSchema` definitions, adds opt-in `--compact` on `kive-mcp` (preserving full evidence while omitting `diagnostics.stats` unless `--metrics` is passed), and adds `--bin-dir` across MCP validation scripts. Wire/schema byte reductions from `--compact` are **not** measured AI token reductions. [M4.2 results](docs/benchmarks/m4.2-results.md) · [M4.2 decisions](docs/decisions/m4.2-stabilization.md)

## Minimal MCP and tiered execution (M4.3, opt-in)

Run `kive-mcp --root fixtures/m1 --scoped --minimal --strategy tiered` over stdio. After initialization, call the single `kive` tool with `{"q":"session.TTL_SECONDS","e":true}` to request a fact with evidence. Omit `e` to fetch the proof separately using `{"op":"e","q":"<ref>"}`. References expire on eviction or restart. Request the fact again to obtain a current reference. A configured SQLite database can retain facts across restarts.

See the [corrected benchmark report](docs/benchmarks/review-699b6b1.md) for the reference size trade-off, provenance limits and revised baseline accounting.

## Verification boundary

The verifier supports flat UTF-8 Python modules, earlier names, explicit local imports and checked signed 64-bit addition and multiplication. It reports a static declaration. Runtime overrides may differ. KIVE never executes target Python. Unsupported, ambiguous, cyclic or missing inputs produce `unknown` for fact queries. The verifier rechecks observed bytes before committing, with one retry on drift. A mutable worktree can change after the final check.

Use an approved input directory and a private cache outside it. Exclusion patterns have limited coverage. Linked Git worktrees require fresh mode. See [source and budget limits](docs/m1.md).

## Development and research

```sh
cargo fetch --locked
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
cargo build --workspace --release --locked --offline
```

**Implemented status (check GitHub Actions for current branch CI):**
- **M1 & M2 (complete):** fresh Python retrieval/verification, SQLite persistence, and selective revalidation.
- **M3 & M3 audit (complete):** read-only stdio MCP server (`kive-mcp`, [details](docs/m3.md), [audit](docs/m3-audit.md)) exposing `find_source`, `inspect_fact`, and `inspect_provenance`.
- **M4 (complete, opt-in):** dependency-scoped `--scoped` fact admission ([consistency model](docs/m4-consistency-model.md), [results](docs/benchmarks/m4-results.md)).
- **M4.1 (experimental, opt-in):** `--strategy auto|fresh|persistent` selector with documented negative held-out results ([results](docs/benchmarks/m4.1-results.md)).
- **M4.2 (complete):** plan-bound MCP concurrency, scoped visit deduplication, strict `outputSchema`, opt-in `--compact`, and configurable `--bin-dir` validation ([results](docs/benchmarks/m4.2-results.md)).
- The [M5 offline harness](benchmarks/m5/README.md) runs 36 deterministic tasks across six arms. Mock token and cost fields remain `null`. Live providers are disabled in this harness.
- **M6–M7 (planned):** scale/crash/platform hardening and research evaluation. [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md)

**Unverified research objectives:** full correctness within scope, zero stale reuse, and no accuracy loss are design targets (not universal guarantees). Experimental targets — ≥40% lower uncached input tokens, ≥25% lower total execution cost, and ≥25% lower repeated-task latency — remain completely unmeasured in real AI-agent sessions. Synthetic Rust/MCP replays and mock-adapter runs validate engine behavior and harness wiring only. [Research protocol](docs/research.md)

## Licensing and project links

KIVE is licensed under [MIT](LICENSE-MIT) OR [Apache-2.0](LICENSE-APACHE). Third-party dependencies retain their respective terms; see [THIRD_PARTY.md](THIRD_PARTY.md) and [licenses/THIRD-PARTY.txt](licenses/THIRD-PARTY.txt).

[Public introduction, presentation and contributor discussions](https://github.com/Gurtejhundal/we-will-name-it)
