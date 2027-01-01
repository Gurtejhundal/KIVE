# KIVE engineering decisions

- **One core library.** The reader, verifier and SQLite adapter have separate modules. Keeping the existing crate boundaries avoids splitting tightly coupled evidence types prematurely. The storage adapter owns SQL and the verifier owns evaluation.
- **Fresh by default.** Explicit database selection preserves the original CLI workflow and gives experiments a reproducible baseline. The migration changes package and executable names while retaining the database schema and verifier identifier.
- **Demand-driven evaluation.** SQLite recursive queries already traverse the old reverse edges. Re-resolve requested inputs before arithmetic reuse. Petgraph would duplicate graph storage at this scale. Consider it if measurements establish a need.
- **Current bytes and current paths.** A missing event cannot certify freshness. Full scans detect new competing directories, deleted files and edits with unchanged timestamps. Consider Notify as an optimization in M4. Preserve a conservative fallback.
- **Separate proof from value.** A moved declaration or equal-valued import changes what the user should see. Reuse pure computation only when the operation and ordered values match. Publish evidence and edges together.
- **Dependencies by milestone.** Consider Tokio for MCP and Criterion for isolated benchmarks when justified. The current regression replay uses real CLI processes.
