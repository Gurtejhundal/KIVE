# KIVE M4 engineering report

**Decision.** Keep full observation as the default. Offer dependency-scoped facts as an experimental opt-in. They substantially reduced logical source traffic when the query needed a small part of the workspace. The small repeated-query case missed the latency objective. The dense ten-file case became slower. The results support measuring computation reuse and evidence refresh separately. They do not establish novelty, physical disk savings or real agent cost savings.

[Independent M3 audit and repair log](../m3-audit.md) · [Architecture and complexity](../m4-architecture.md) · [Consistency model](../m4-consistency-model.md) · [Raw measurements](m4/raw.csv) · [Derived summary](m4/summary.json) · [Edit traces](m4/edits.csv) · [Host](m4/host.json)

## Release results

The configurations use the same current binary and verifier. Fresh has no database. Full uses the original M2/M3 full-observation policy with the shared audit repairs and instrumentation. Scoped uses SQLite plus `--scoped`. The full comparator includes M4's shared sorted directory inventory, so timing differences compare policies within the same build. The [historical counts](migration.md) and original CLI and MCP tests were preserved independently. Negative percentages mean a decrease. The tables count application operations. A reduction in candidate hits can reflect fewer lookups.

### Original 100 edits, separate CLI process per answer

Seed 5368945. Each configuration had one seed query outside the totals. All three matched the expected values, abstentions and verified evidence on every edit. Both persistent modes saved 380 of 490 parses. Scoped mode avoided 300 initial and 300 final source reads. Only 190 module observations per pass were needed for this closure. It still inspected all 1,180 directory entries across both passes.

| Metric | Fresh | M2/M3 full | M4 scoped | Scoped vs full |
|---|---:|---:|---:|---:|
| Python reads | 980 | 980 | 380 | −61.2% |
| Of which final validation | 490 | 490 | 190 | −61.2% |
| Source bytes | 61,900 | 61,900 | 18,468 | −70.2% |
| Of which final bytes | 30,950 | 30,950 | 9,234 | −70.2% |
| Reader opens incl. controls | 980 | 1,180 | 580 | −50.8% |
| Control reads | 0 | 200 | 200 | unchanged |
| Control bytes | 0 | 4,200 | 4,200 | unchanged |
| Metadata calls | 3,540 | 4,140 | 2,140 | −48.3% |
| Directory enumerations | 200 | 200 | 200 | unchanged |
| Directory entries | 1,180 | 1,180 | 1,180 | unchanged |
| Source fingerprints | 490 | 490 | 190 | −61.2% |
| Source bytes hashed | 30,950 | 30,950 | 9,234 | −70.2% |
| Parsed files | 490 | 110 | 110 | unchanged |
| Candidate lookups | 0 | 670 | 370 | −44.8% |
| Candidate hits | 0 | 559 | 259 | −53.7% |
| Candidate misses | 0 | 111 | 111 | unchanged |
| Data SELECT calls | 0 | 770 | 570 | −26.0% |
| SQLite row changes | 0 | 818 | 818 | unchanged |
| Newly dirty claims | 0 | 179 | 179 | unchanged |
| Resolved claims | 180 | 180 | 180 | unchanged |
| Verifier visits | 320 | 320 | 320 | unchanged |
| Scoped planner visits | 0 | 0 | 320 | added |
| Reused bindings | 0 | 113 | 113 | unchanged |
| Evaluated bindings | 180 | 67 | 67 | unchanged |
| Arithmetic | 70 | 30 | 30 | unchanged |
| Validation retries | 0 | 0 | 0 | unchanged |
| Process CPU ms (sum) | 1031.25 | 1656.25 | 1390.63 | −16.0% |
| Maximum peak working set KiB | 6,464 | 7,876 | 7,960 | +1.1% |
| Median wall ms | 20.86 | 26.98 | 25.60 | −5.1% |
| p95 wall ms | 25.37 | 33.58 | 30.93 | −7.9% |
| Correct verified | 60 | 60 | 60 | unchanged |
| Correct Unknown | 40 | 40 | 40 | unchanged |
| Mismatches | 0 | 0 | 0 | unchanged |
| Observed stale evidence or answers | 0 | 0 | 0 | unchanged |

### Extended 1,000 edits, three persistent MCP processes

One server per arm, including the stateless fresh verifier. Initialization and the initial seed query are separate from mixed timings. Same generator, continuous state and seed. The first 100 edit records equal the original sequence. All 1,000 results per arm agreed with expectations and each other.

| Metric | Fresh | M2/M3 full | M4 scoped | Scoped vs full |
|---|---:|---:|---:|---:|
| Python reads | 9,650 | 9,650 | 3,800 | −60.6% |
| Of which final validation | 4,825 | 4,825 | 1,900 | −60.6% |
| Source bytes | 621,264 | 621,264 | 186,670 | −70.0% |
| Of which final bytes | 310,632 | 310,632 | 93,335 | −70.0% |
| Reader opens incl. controls | 9,650 | 11,650 | 5,800 | −50.2% |
| Control reads | 0 | 2,000 | 2,000 | unchanged |
| Control bytes | 0 | 42,000 | 42,000 | unchanged |
| Metadata calls | 34,950 | 40,950 | 21,400 | −47.7% |
| Directory enumerations | 2,000 | 2,000 | 2,000 | unchanged |
| Directory entries | 11,650 | 11,650 | 11,650 | unchanged |
| Source fingerprints | 4,825 | 4,825 | 1,900 | −60.6% |
| Source bytes hashed | 310,632 | 310,632 | 93,335 | −70.0% |
| Parsed files | 4,825 | 1,099 | 1,099 | unchanged |
| Candidate lookups | 0 | 6,625 | 3,700 | −44.2% |
| Candidate hits | 0 | 5,525 | 2,600 | −52.9% |
| Candidate misses | 0 | 1,100 | 1,100 | unchanged |
| Data SELECT calls | 0 | 7,625 | 5,700 | −25.2% |
| SQLite row changes | 0 | 8,201 | 8,201 | unchanged |
| Newly dirty claims | 0 | 1,802 | 1,802 | unchanged |
| Resolved claims | 1,800 | 1,800 | 1,800 | unchanged |
| Verifier visits | 3,200 | 3,200 | 3,200 | unchanged |
| Scoped planner visits | 0 | 0 | 3,200 | added |
| Reused bindings | 0 | 1,171 | 1,171 | unchanged |
| Evaluated bindings | 1,800 | 629 | 629 | unchanged |
| Arithmetic | 700 | 295 | 295 | unchanged |
| Validation retries | 0 | 0 | 0 | unchanged |
| Process CPU ms (sum) | 3140.63 | 6234.38 | 4890.63 | −21.6% |
| Maximum peak working set KiB | 8,612 | 10,832 | 10,756 | −0.7% |
| Median wall ms | 3.00 | 7.83 | 6.59 | −15.8% |
| p95 wall ms | 3.94 | 9.32 | 8.06 | −13.5% |
| Correct verified | 600 | 600 | 600 | unchanged |
| Correct Unknown | 400 | 400 | 400 | unchanged |
| Mismatches | 0 | 0 | 0 | unchanged |
| Observed stale evidence or answers | 0 | 0 | 0 | unchanged |

## Cold, warm, edits and failures

Cells show median / nearest-rank p95 in milliseconds. Every named scenario was repeated in ten new four-file fixtures in the same sequence. Cold CLI includes process creation and creation of a new database where applicable. Restart CLI reopens it in another process. Restart MCP is the first fact after connecting a new server to the existing database. It excludes initialization. Repeated MCP uses the same server. The eight-request row is time for a **whole pipelined batch** with counters summed over eight calls. In this workload immediate transactions and lock waits can dominate persistence. Individual latency is not batch latency divided by eight.

| Workload | n per arm | Fresh ms | Full SQLite ms | Scoped SQLite ms | Median change vs full |
|---|---:|---:|---:|---:|---:|
| cold_cli | 10 | 19.26 / 20.54 | 26.67 / 28.61 | 26.25 / 31.94 | −1.6% |
| restart_cli | 10 | 19.16 / 19.69 | 21.45 / 22.18 | 20.53 / 23.00 | −4.3% |
| restart_mcp | 10 | 2.73 / 3.57 | 4.17 / 5.26 | 3.26 / 4.14 | −21.9% |
| repeat | 10 | 2.38 / 3.67 | 3.27 / 3.96 | 2.94 / 3.63 | −10.1% |
| unrelated | 10 | 2.37 / 3.04 | 7.77 / 9.56 | 3.23 / 4.09 | −58.4% |
| constant | 10 | 2.37 / 3.34 | 7.48 / 8.03 | 6.87 / 7.58 | −8.2% |
| comment | 10 | 2.38 / 3.17 | 7.58 / 8.61 | 6.90 / 8.29 | −9.0% |
| format | 10 | 2.49 / 3.11 | 7.25 / 47.90 | 6.66 / 27.11 | −8.1% |
| equivalent | 10 | 2.47 / 3.98 | 7.73 / 11.95 | 6.59 / 7.73 | −14.8% |
| replacement | 10 | 3.02 / 3.68 | 8.30 / 9.09 | 7.41 / 8.51 | −10.8% |
| deleted | 10 | 2.46 / 2.96 | 7.21 / 8.79 | 5.95 / 10.11 | −17.6% |
| recovery | 10 | 2.83 / 3.29 | 7.12 / 9.20 | 6.49 / 7.26 | −8.9% |
| rename | 10 | 2.60 / 3.55 | 7.40 / 10.98 | 6.19 / 7.60 | −16.4% |
| new_candidate | 10 | 3.11 / 3.55 | 8.04 / 9.97 | 6.54 / 7.80 | −18.7% |
| same_size | 10 | 2.93 / 4.95 | 7.92 / 11.66 | 6.57 / 7.42 | −17.1% |
| preserved_time | 10 | 3.30 / 3.58 | 8.37 / 10.22 | 7.28 / 22.06 | −13.0% |
| no_event | 10 | 3.23 / 4.04 | 8.35 / 41.03 | 6.54 / 36.15 | −21.7% |
| burst_no_events | 10 | 3.16 / 3.90 | 8.14 / 9.90 | 6.99 / 7.85 | −14.1% |
| branch | 10 | 2.90 / 3.60 | 9.71 / 10.56 | 7.16 / 8.74 | −26.3% |
| concurrent8 | 10 | 13.46 / 13.78 | 144.31 / 181.76 | 135.91 / 145.81 | −5.8% |
| corrupt | 10 | 3.37 / 3.98 | 4.26 / 5.40 | 2.69 / 3.41 | −37.0% |
| rebuilt_cli | 10 | 20.46 / 43.48 | 28.92 / 32.99 | 25.59 / 29.09 | −11.5% |
| writer | 50 | 4.95 / 21.84 | 9.06 / 40.33 | 6.56 / 38.41 | −27.5% |

- Constant changed 1,800 to 2,700. Comment, spacing, equivalent expression and an equal-valued switch to defaults preserved the value. Deletion and rename abstained. Creation restored 2,100. Same-size and preserved-time edits yielded 2,160 and 2,220. A missed notification was represented by a write with no event, returning 2,280. A burst of 64 replacements without notification ended at 3,780. KIVE installs no watcher. This exercises the zero-event path, **not a real OS queue overflow**. The branch case changed a fixture HEAD label and opened a new persistent partition.
- Corruption deliberately changed stored integers while preserving their old checksums. Each persistent query returned Unknown. Fresh still produced 3,780. These intentionally different outcomes are excluded from equivalence counts. After stopping servers, moving the private damaged test databases aside and starting clean, all modes returned 3,780. The Rust tests also cover failed publication and damaged analysis. No simulated power failure.
- During 514 successful atomic replacements of one settings file, each mode ran 50 calls. Fresh/full/scoped observed 36/32/22 retries and 22/20/18 Unknown responses. Every verified value, range and digest matched one of the two complete generated versions. After the writer stopped, all three matched 2,700. A concurrent edit prevents a unique wall-clock oracle. These checks cannot establish linearizability or exclude an older complete observation.
- A first draft of the SDK scoped check expected a full scan to parse zero files after a scoped-only seed. Measured two, both outside the initial closure. The final regression checks zero same-policy parses and exactly two additional full-policy parses. During artifact review, two MCP summary fields were found missing due to JSON key order. The exporter now selects counters by name. Regeneration from CSV retained every previously emitted metric. Early measurements preceding hard-link protection are excluded from these results.

## Size and density

Modules form deterministic groups of ten. Independent modules define a literal. Sparse consumers reference the first module in their group. In a dense group each successive module imports and sums every earlier value. Querying m9.V9 reaches 1, 2 or 10 modules respectively. Dense here means a complete DAG **within each group**. The 10,000-file case still has at most ten relevant modules. This is a localization experiment, not a 10,000-node proof. The script asserts 1, 1 and 256 and compares complete responses. Per-arm warm timings follow one untimed-for-warm but separately recorded indexing call.

| Workload | n per arm | Fresh ms | Full SQLite ms | Scoped SQLite ms | Median change vs full |
|---|---:|---:|---:|---:|---:|
| 10 independent | 10 | 3.83 / 5.09 | 5.80 / 7.64 | 2.37 / 2.92 | −59.2% |
| 10 sparse | 10 | 4.19 / 5.29 | 5.29 / 7.34 | 2.97 / 3.85 | −43.7% |
| 10 dense | 10 | 6.50 / 7.51 | 7.46 / 9.08 | 8.91 / 10.50 | +19.4% |
| 100 independent | 10 | 29.53 / 32.19 | 30.68 / 33.51 | 2.79 / 3.46 | −90.9% |
| 100 sparse | 10 | 30.62 / 34.49 | 30.90 / 38.78 | 3.10 / 3.81 | −90.0% |
| 100 dense | 10 | 34.80 / 45.19 | 34.59 / 36.84 | 7.71 / 9.65 | −77.7% |
| 1000 independent | 10 | 291.64 / 444.29 | 296.19 / 423.62 | 3.47 / 5.19 | −98.8% |
| 1000 sparse | 10 | 256.91 / 263.82 | 260.07 / 263.57 | 3.47 / 3.97 | −98.7% |
| 1000 dense | 10 | 287.68 / 297.60 | 273.75 / 283.20 | 6.96 / 7.43 | −97.5% |
| 10000 independent | 5 | 2623.67 / 2637.66 | 2651.71 / 2713.83 | 10.61 / 13.51 | −99.6% |
| 10000 sparse | 5 | 2658.31 / 2700.76 | 2683.11 / 2695.28 | 11.34 / 11.50 | −99.6% |
| 10000 dense | 5 | 2978.79 / 3026.59 | 2807.32 / 2842.79 | 14.79 / 16.69 | −99.5% |

| First call, ms (one sample) | Fresh | Full | Scoped | Full / scoped reads | Scoped entries inspected |
|---|---:|---:|---:|---:|---:|
| 10 independent | 4.07 | 11.72 | 6.84 | 20 / 2 | 22 |
| 10 sparse | 6.08 | 15.58 | 10.79 | 20 / 4 | 22 |
| 10 dense | 5.32 | 18.24 | 19.97 | 20 / 20 | 22 |
| 100 independent | 29.99 | 78.28 | 8.48 | 200 / 2 | 202 |
| 100 sparse | 31.87 | 60.23 | 11.78 | 200 / 4 | 202 |
| 100 dense | 35.30 | 91.32 | 21.49 | 200 / 20 | 202 |
| 1000 independent | 337.98 | 509.58 | 10.83 | 2000 / 2 | 2002 |
| 1000 sparse | 264.48 | 401.64 | 9.02 | 2000 / 4 | 2002 |
| 1000 dense | 297.52 | 423.26 | 15.48 | 2000 / 20 | 2002 |
| 10000 independent | 2571.76 | 3440.20 | 16.16 | 20000 / 2 | 20002 |
| 10000 sparse | 2621.09 | 3288.32 | 17.16 | 20000 / 4 | 20002 |
| 10000 dense | 2957.88 | 3633.39 | 23.54 | 20000 / 20 | 20002 |

Results include indexing, checksum work, SQLite changes, directory enumeration and final validation inside the timed call. At 10,000 sparse modules the scoped query read four source files counting repeats but still inspected 20,002 names including the fixture Git directory across two passes. A bigger directory remains expensive. At ten dense modules both policies read 20 sources per query and planning added work. No universal crossover or asymptotic latency claim follows.

## Reproduction and instrumentation

Run from the local KIVE root with stable Rust, a native C compiler, uv and Python 3.12. Use the included [harness](../../benchmarks/m4.py). Keep fresh runs separate from the archived data.

```sh
cargo fetch --locked
cargo build --workspace --locked --offline --release
cargo test --workspace --locked --offline -- --nocapture
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m4.py --out target/m4-reproduction
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m4.py --out target/m4-reproduction --summarize
uv run --no-project --python 3.12 --with mcp==2.4.1 python tests/mcp/demo.py
```

- Windows 11 build 26300, AMD Ryzen 7 5800HS, 16 logical CPUs, about 15.4 GiB accessible RAM, Rust 1.101.0 x86_64-pc-windows-gnu, Python 3.12.16. All fixtures and SQLite files were isolated in temporary subdirectories of target. The independent demo uses mcp 2.4.1. The benchmark uses its own stdio framing with protocol 2025-11-25 and blake3 1.0.12. All three arms use the same 4 MiB output budget and explicitly raised workspace limits. The original tests separately exercise default limits. Never use Python -O because assertions are oracles.
- Three CLI and three MCP warm-ups per arm are recorded separately. Arm order rotates with step for paired comparisons. The benchmark includes 4,488 rows covering 4,698 fact calls including warm-ups, seed and batch calls. Release CSV uses LF-normalized starting fixtures and a local symbolic HEAD. The primary Rust baseline is unchanged. Mixed edits follow the M2 wrapping 64-bit generator, Fisher-Yates permutations of edits 0–9 and deterministic theme, CRLF and UTF-8 changes. [Trace](m4/edits.csv) gives the step, opcode, target, operands and expectation. The harness computes the expected product or refusal independently, checks ordered declarations and re-reads each evidence file for byte ranges, lines and full BLAKE3 digests outside the timer. CSV stores a short first-evidence digest for identification only.
- CLI time includes process startup, arguments, query, output and exit. MCP time includes local request serialization, pipes, server work and decoding. MCP process startup, negotiation, generator writes, fixture creation, oracle and teardown are outside those times. Cold means new process or new KIVE cache as labeled. No OS cache flush. File page cache, antivirus, CPU scheduling, concurrent local validation during part of the run and storage latency were uncontrolled. Counts are more portable than timings. This is a single host and history. Adjacent edits are correlated. At n=5 or 10 the p95 is the maximum. Reported precision is descriptive, not statistical confidence.
- `files_read` counts successful logical Python content reads. `opens` counts reader open attempts including HEAD and ignore controls. Source byte and hash counts exclude controls, checksums, memo signatures and serialization. Metadata counts explicit directory-entry, ignore, Git path, file-handle metadata and Windows link-count checks in the reader. It excludes root canonicalization, cache-path checks, implicit OS work and SQLite internal calls. Directory scans and names are separate. Validation counters are subsets. No physical device I/O was measured.
- Candidate lookups are analysis and memo SELECTs. Hits include candidates later rejected by differing signatures. Data SELECTs also include digest retrieval. Scope, schema, internal SQLite work and reads inside mutation statements are excluded. Row changes use connection total_changes after scope setup, including attempted changes before a possible rollback. Invalidations count transitions to dirty. Revalidated counts successful binding resolutions including newly computed values. Planner and verifier visits include duplicate references. Counters are cheap per-request integers. CLI emits them under `--stats`, MCP includes the extended block under `--metrics` or `--scoped`.
- Wall time uses perf_counter_ns. On Windows GetProcessTimes samples kernel plus user CPU, coarse enough to yield zero per short call. K32GetProcessMemoryInfo gives peak working set for the process lifetime. MCP peaks are cumulative within the session. These are neither allocation deltas nor per-query resident averages. CPU and memory columns are empty on unsupported hosts. The derived summary groups by case and arm, sums counters, reports wall median/p95 and maximum and median observed peaks. The raw CSV is authoritative.

## Live SDK demonstration

The [demo](../../tests/mcp/demo.py) copies fixtures, launches the compiled Rust stdio server, initializes and discovers tools, edits files from the client process and compares each answer to a fresh CLI invocation. It closes the first server and launches a second on the same SQLite file. Observed output follows.

```text
kive-mcp 2025-11-25 find_source, inspect_fact, inspect_provenance
step          result   reads parses reuse arith  first evidence
initial       1800         4      2     0     1  settings.py:1 9932819d51
repeat        1800         4      0     3     0  settings.py:1 9932819d51
unrelated     1800         4      0     3     0  settings.py:1 9932819d51
relevant      2700         4      1     0     1  settings.py:1 5e97ce7f95
comment       2700         4      1     3     0  settings.py:2 f9c777e7bf
replacement   2700         4      2     2     0  defaults.py:1 5e97ce7f95
deletion      Unknown      2      0     0     0  -
recovery      2100         4      1     0     1  defaults.py:1 7cc290a7f5
restart       2100         4      0     3     0  defaults.py:1 7cc290a7f5
```

## Assessment and remaining questions

1. Reusing computations while independently refreshing evidence worked in these samples. A comment shifted the declaration and changed the digest while three memo values survived. Replacing the dependency rebuilt edges and evidence without redoing multiplication.
2. The 100-edit source-read and byte targets of 50% were exceeded, at 61.2% and 70.2%. The original parsing reduction was preserved. Persistence by itself did not eliminate reads. Explicit dependency scoping did. Both policies revalidate participating bytes. Their workspace admission gates differ outside the measured domain.
3. The 25% median latency target was missed on repeated four-file MCP calls (10.1%), mixed CLI (5.1%) and mixed MCP (15.8%). It was exceeded on several localized synthetic workloads, including ten sparse files. Dense ten-file calls regressed. Fresh was fastest on small mixed workloads. Maintaining SQLite, serialized writes and additional planning can outweigh avoided work.
4. Mutable workspaces require observation and still admit races. Pinned immutable inputs might avoid final rereads and enable trustworthy manifest reuse. No immutable implementation or head-to-head measurement was made.
5. Zero observed mismatches or stale verified evidence on deterministic paired fact workloads is an empirical result. It cannot prove perfect freshness. There are no agent token or financial measurements. Future M5 should compare actual model sessions on held-out repositories with matched tools and tasks, recording setup, fallback reads, abstentions, quality, token accounting, latency and cost per correct task. M5 work has not started.

M3 can proceed to maintainer review as a local experimental adapter. M4 is suitable for review as opt-in research code. Before broader publication run Linux and macOS checks, review the filesystem trust assumptions and scoped admission policy, and replicate timings on independent hosts. Keep release and production claims separate from this Windows evidence.
