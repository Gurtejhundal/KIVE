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

KIVE still reads each eligible file twice. Token usage, latency and cost in real agent sessions remain unmeasured. [Reproduction report](docs/benchmarks/migration.md)

## Verification boundary

The verifier supports flat UTF-8 Python modules, earlier names, explicit local imports and checked signed 64-bit addition and multiplication. It reports a static declaration. Runtime overrides may differ. KIVE never executes target Python. Unsupported, ambiguous, cyclic or missing inputs produce `unknown` for fact queries. The verifier rechecks observed bytes before committing, with one retry on drift. A mutable worktree can change after the final check.

Use an approved input directory and a private cache outside it. Exclusion patterns have limited coverage. Linked Git worktrees require fresh mode. See [source and budget limits](docs/m1.md).

## Development and research

```sh
cargo fetch --locked
cargo test --workspace --locked --offline
cargo test -p kive-cli --locked --offline --test m2 seeded_mixed_edits -- --nocapture
```

M1 and M2 are implemented. Read-only MCP access and local client testing are next, followed by I/O optimization, agent comparisons, reliability and release evaluation. [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md)

Our research targets are full correctness within scope, zero stale reuse and no accuracy loss. We aim to test whether uncached input tokens can fall by at least 40%, total execution cost by 25% and repeated-task latency by 25%. Measure coverage and abstention alongside correctness. [Research protocol](docs/research.md)

## Licensing and project links

KIVE contributions are licensed under [MIT](LICENSE-MIT) OR [Apache-2.0](LICENSE-APACHE). The [original repository license](LICENSE) and [third-party notices](THIRD_PARTY.md) retain their respective terms.

[Public introduction, presentation and contributor discussions](https://github.com/Gurtejhundal/we-will-name-it)
