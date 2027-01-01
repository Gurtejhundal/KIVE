# Third-party dependencies for M1 through M4.3

Original project contributions use MIT OR Apache-2.0. M1–M3 use published Rust packages through their APIs. [Cargo.lock](Cargo.lock) records exact versions and registry checksums for the workspace. [Packaged notices](licenses/THIRD-PARTY.txt) group identical license texts by package, version and upstream filename, including build, test and platform-specific dependencies. Include the notices with distributed binaries.

| Dependency | Integration | Upstream terms |
|---|---|---|
| [tree-sitter 0.27.3](https://docs.rs/crate/tree-sitter/0.27.3/source/) | Source parser and node traversal in the engine | MIT and the included Unicode notice |
| [tree-sitter-python 0.25.0](https://docs.rs/crate/tree-sitter-python/0.25.0/source/) | Python grammar | MIT |
| [blake3 1.8.9](https://docs.rs/crate/blake3/1.8.9/source/) | Whole-file fingerprints and fixture checks | CC0-1.0 OR Apache-2.0 OR Apache-2.0 WITH LLVM-exception |
| [ignore 0.4.35](https://docs.rs/crate/ignore/0.4.35/source/) | Root ignore rules | Unlicense OR MIT |
| [libc 0.2.192](https://docs.rs/crate/libc/0.2.192/source/) | Unix file-open flags | MIT OR Apache-2.0 |
| [getrandom 0.4.4](https://docs.rs/crate/getrandom/0.4.4/source/) | Operating system randomness for ephemeral MCP evidence references | MIT OR Apache-2.0 |
| [serde 1.0.230](https://docs.rs/crate/serde/1.0.230/source/) | Engine output serialization | MIT OR Apache-2.0 |
| [serde_json 1.0.158](https://docs.rs/crate/serde_json/1.0.158/source/) | CLI and MCP output serialization and test assertions | MIT OR Apache-2.0 |
| [clap 4.6.10](https://docs.rs/crate/clap/4.6.10/source/) | CLI and MCP server startup arguments | MIT OR Apache-2.0 |
| [tempfile 3.27.0](https://docs.rs/crate/tempfile/3.27.0/source/) | Isolated acceptance fixtures | MIT OR Apache-2.0 |
| [rusqlite 0.44.0](https://docs.rs/crate/rusqlite/0.44.0/source/) | Engine transactions, prepared queries and test inspection | MIT |
| [libsqlite3-sys 0.41.0](https://docs.rs/crate/libsqlite3-sys/0.41.0/source/) | Native bindings with bundled [SQLite 3.55.0](https://www.sqlite.org/copyright.html) | MIT for the wrapper, public domain for SQLite core |
| [rmcp 3.17.1](https://docs.rs/crate/rmcp/3.17.1/source/) | Official Rust MCP SDK (`server`, `transport-io`, default features off) | Apache-2.0 (see included MIT-to-Apache-2.0 transition notice) |
| [tokio 1.55.1](https://docs.rs/crate/tokio/1.55.1/source/) | Async stdio runtime and blocking worker pool for `kive-mcp` | MIT |
| [schemars 1.2.3](https://docs.rs/crate/schemars/1.2.3/source/) | JSON Schema generation for MCP tool inputs | MIT |

M2 review on 2027-01-01 covered 81 locked third-party packages. Added the selected license texts for the 14 newly resolved packages, including the Zlib notice for Orson Peters' foldhash and the [upstream MIT license for rsqlite-vfs](https://github.com/Spxg/sqlite-wasm-rs/blob/3d8318430bacd7d6a1aafdf5b5e54fb0fee8d451/LICENSE) at the package's recorded revision. SQLite handles reverse dependency traversal through a recursive query. The Rust wrappers and SQLite are unmodified. See the [M2 offline replay](docs/m2.md).

M3 review on 2027-01-01 covered 128 locked third-party packages. Added 47 packages for `kive-mcp` via `rmcp 3.17.1` (default features disabled, enabling only `server` and `transport-io`), `tokio 1.55.1` (`macros`, `rt-multi-thread`) and `schemars 1.2.3`. No native C dependencies were added. `rmcp 3.17.1` carries an upstream MIT-to-Apache-2.0 transition preamble in its `LICENSE` file, which is included verbatim in [licenses/THIRD-PARTY.txt](licenses/THIRD-PARTY.txt). `unicode-general-category 1.1.0` uses Apache-2.0 (included verbatim), and `unicode-normalization 0.1.26` includes both `LICENSE-MIT` and `LICENSE-UNICODE` (`Unicode-3.0`). Dual-licensed packages select MIT where offered (`tinyvec 1.13.3` uses `LICENSE-MIT.md`). The optional independent Python MCP client validation (`mcp 2.4.1`, MIT) ran externally via `uv` and is not a workspace dependency. See the [M3 MCP guide](docs/m3.md).

Reviewed 2026-12-31 (M1) and 2027-01-01 (M2, M3). The bundled texts use MIT where offered, Apache-2.0 for blake3, constant_time_eq, rmcp and unicode-general-category, and the applicable additional Unicode terms. All integrations use unmodified registry releases. On upgrades, review the locked dependency graph, native sources, enabled features and notices, then replay the [offline checks](docs/m1.md).

## Audit and M4

The engine now directly enables the already inventoried Windows-only windows-sys 0.61.2 (MIT OR Apache-2.0) for process identity and file information. M4 adds no new locked packages. All 47 added M3 registry license texts were compared with installed sources. The inventory script checks declared expressions and notice headers across 128 packages. Keep both root copyright notices in LICENSE-MIT and retain LICENSE-APACHE.

External test tooling includes [jsonschema](https://pypi.org/project/jsonschema/) (MIT) for wire schema checks and [blake3 1.0.12](https://pypi.org/project/blake3/1.0.12/) (CC0-1.0 OR Apache-2.0) for independent fixture digest checks. These Python packages are installed separately for development. No Python package is shipped with KIVE. Notify and Petgraph were evaluated and remain outside this dependency graph.

## M4.1

No new Rust dependency or feature change. The 128-package inventory remains the M3/M4 inventory. The profiling, SDK and benchmark scripts use the Python standard library plus the existing separately installed mcp 2.4.1 (MIT), jsonschema 4.26.0 (MIT) and blake3 1.0.12 (CC0-1.0 OR Apache-2.0) tools. The [algorithm references](docs/m4.1-architecture.md) describe background ideas. No third-party algorithm source was copied.
