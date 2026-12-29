# ADR-002: SQLite ownership

## Decision

Core owns `runtime_data/pios.db`. Other services do not open that file.

## Why

Project identity, evidence hashes, and audit history need one writer. Shared SQLite access across processes would make ownership unclear.

## Consequence

Gateway and later services call core over HTTP for canonical records. RAG indexes, when added, live outside the core database.
