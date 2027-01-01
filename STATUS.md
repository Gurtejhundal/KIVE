# KIVE status

M1 and M2 were reproduced locally on Windows with 12 M1 tests, 10 M2 tests and one contracts doctest passing. The seeded edit replay matched the original counters. See [results](docs/benchmarks/migration.md). Check the current commit's GitHub Actions for platform status.

The migration found no M3 implementation. The next proposed task is to design read-only MCP tools over the existing engine API and test a local stdio client after authorization. Keep workspace selection operator-controlled. The CLI exposes search, fact inspection and operator reset today. Historical refresh explanations remain planned.

The reader still scans all eligible files twice. Keep fresh comparison and independent oracles as the correctness baseline. [Context](PROJECT_CONTEXT.md) · [Test commands](CONTRIBUTING.md)
