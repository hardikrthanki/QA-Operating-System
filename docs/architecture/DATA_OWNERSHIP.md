# Data ownership

## Core

Core owns canonical records:

- Project identity, profile, repository path, Git branch, and commit
- Environment URLs and allowlist state
- Credential labels only
- Source file hashes and stored spec paths
- Requirements, test cases, executions, and evidence hashes
- Append-only audit events

SQLite is the Stage 1 store. `runtime_data/projects/<project UUID>/` holds specs, generated safe runner scripts, screenshots, and logs.

## RAG

RAG may store retrieval indexes under `runtime_data/rag/` in Stage 3. Those indexes are derived. The imported specification remains the source.

## AIR

AIR may write screenshots and logs during a run, then must register each artifact with core, including SHA-256. Core remains the evidence registry.

## Secrets

Windows Credential Manager stores secret values. No service writes passwords or tokens to SQLite, logs, or project profiles.

## History

Evidence and audit rows stay append-only. A later migration may move tables, but it must preserve identifiers, hashes, and timestamps.
