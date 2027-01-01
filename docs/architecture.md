# KIVE architecture and design goals

Source remains authoritative. M1 and M2 implement the static subset described in [the reader guide](m1.md) and [the persistence guide](m2.md). The sections below also describe longer-term design goals.

## Read Engine
Resolve a task into relevant symbols, claims and evidence. Rank candidates using lexical, structural and optionally semantic retrieval. Prefer compact valid evidence when sufficient; expand to source excerpts or full files when uncertainty warrants it.

## Knowledge Engine
Store claims with stable identifiers, source locations and content fingerprints, dependency IDs, verification method, status and revision. Suggested statuses: verified, stale, unknown, contradicted. Model-generated summaries are not automatically verified.

## Revalidation Engine
Observe filesystem or Git changes. Map edits to changed symbols and evidence, propagate invalidation along dependency edges, then run deterministic checks, tests or model-assisted review as appropriate. If impact cannot be established safely, invalidate conservatively. Never silently serve stale claims as verified.

## Information layers
Original source; structural symbols; relationships; semantic claims; verified findings; change history.

## Example lifecycle
1. Index an authentication module.
2. Extract and verify a session-expiry claim.
3. Retrieve that claim in a later session.
4. Detect an expiry constant change.
5. Invalidate dependent claims and reverify them.
6. Return updated evidence or unknown status.

## Integration
Expose retrieval and verification operations through a CLI or MCP interface. Treat repository content as untrusted data, isolate workspaces, and avoid indexing secrets. Agent compatibility requires an explicit integration.

## Rust interfaces

The [contracts crate](../crates/contracts/src/lib.rs) defines the first static integer experiment. A query identifies the workspace, revision and symbol. KnowledgeStore returns an untrusted candidate. Reader locates current source evidence. Revalidator checks the expression and dependencies, then returns Verified with evidence or Unknown with a reason. Save only current verified claims. Reject a changed snapshot before committing.

| Component | Proposed technology |
|---|---|
| Reader | Tree-sitter |
| Storage and graph | SQLite and Petgraph |
| File events and fingerprints | Notify and BLAKE3 |
| Serialization and runtime | Serde and Tokio |
| Agent tools | Clap CLI and MCP |

Petgraph, Notify and Tokio are conditional. MCP is planned. The initial contracts crate has no third-party dependencies. File events are hints. Recheck digests even if no event arrived. See the [edit walkthrough](timeout-walkthrough.md).
