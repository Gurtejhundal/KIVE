# Third-party dependencies for M1 and M2

Original project contributions use MIT OR Apache-2.0. M1 uses published Rust packages through their APIs. [Cargo.lock](Cargo.lock) records exact versions and registry checksums for the workspace. [Packaged notices](licenses/THIRD-PARTY.txt) group identical license texts by package, version and upstream filename, including build, test and platform-specific dependencies. Include the notices with distributed binaries.

| Dependency | Integration | Upstream terms |
|---|---|---|
| [tree-sitter 0.27.3](https://docs.rs/crate/tree-sitter/0.27.3/source/) | Source parser and node traversal in the engine | MIT and the included Unicode notice |
| [tree-sitter-python 0.25.0](https://docs.rs/crate/tree-sitter-python/0.25.0/source/) | Python grammar | MIT |
| [blake3 1.8.9](https://docs.rs/crate/blake3/1.8.9/source/) | Whole-file fingerprints and fixture checks | CC0-1.0 OR Apache-2.0 OR Apache-2.0 WITH LLVM-exception |
| [ignore 0.4.35](https://docs.rs/crate/ignore/0.4.35/source/) | Root ignore rules | Unlicense OR MIT |
| [libc 0.2.192](https://docs.rs/crate/libc/0.2.192/source/) | Unix file-open flags | MIT OR Apache-2.0 |
| [serde 1.0.230](https://docs.rs/crate/serde/1.0.230/source/) | Engine output serialization | MIT OR Apache-2.0 |
| [serde_json 1.0.158](https://docs.rs/crate/serde_json/1.0.158/source/) | CLI output and test assertions | MIT OR Apache-2.0 |
| [clap 4.6.10](https://docs.rs/crate/clap/4.6.10/source/) | CLI arguments | MIT OR Apache-2.0 |
| [tempfile 3.27.0](https://docs.rs/crate/tempfile/3.27.0/source/) | Isolated acceptance fixtures | MIT OR Apache-2.0 |
| [rusqlite 0.44.0](https://docs.rs/crate/rusqlite/0.44.0/source/) | Engine transactions, prepared queries and CLI test inspection | MIT |
| [libsqlite3-sys 0.41.0](https://docs.rs/crate/libsqlite3-sys/0.41.0/source/) | Native bindings with bundled [SQLite 3.55.0](https://www.sqlite.org/copyright.html) | MIT for the wrapper, public domain for SQLite core |

M2 review on 2027-01-01 covered 81 locked third-party packages. Added the selected license texts for the 14 newly resolved packages, including the Zlib notice for Orson Peters' foldhash and the [upstream MIT license for rsqlite-vfs](https://github.com/Spxg/sqlite-wasm-rs/blob/3d8318430bacd7d6a1aafdf5b5e54fb0fee8d451/LICENSE) at the package's recorded revision. SQLite handles reverse dependency traversal through a recursive query. The Rust wrappers and SQLite are unmodified. See the [M2 offline replay](docs/m2.md).

Reviewed 2026-12-31. The bundled texts use MIT where offered, Apache-2.0 for blake3 and constant_time_eq, and the applicable additional Unicode terms. All integrations use unmodified registry releases. On upgrades, review the locked dependency graph, native sources, enabled features and notices, then replay the [offline checks](docs/m1.md).
