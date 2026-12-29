# Service boundaries

## Gateway

Owns the public HTTP surface used by the UI. It does not own project records, secrets, or evidence files. It forwards `/projects` and related routes to core and aggregates health.

## Core

Owns organizations, the local user, projects, environments, credential labels, source registry, requirements, test cases, executions, evidence hashes, and the audit ledger during Stage 1. SQLite lives under `runtime_data/pios.db`. Secret values stay in Windows Credential Manager.

## MCP

Owns tool registration, discovery, permission checks, and tool-execution audit. Stage 1 exposes only a health stub.

## RAG

Owns document ingestion indexes and retrieval. Retrieved passages must cite source file, hash, and location. RAG output is not source truth. Stage 1 exposes only a health stub.

## RIE

Owns requirement understanding, business rules, ambiguity, dependency, risk, and test design. Stage 1 leaves the current analysis and approval flows in core.

## AIR

Owns test execution, Playwright, later API and read-only database checks, and coverage calculations. Stage 1 leaves the current gated smoke runner in core.

## RI

Owns release risk, recommendations, and the human sign-off record. Not started in Stage 1.

## OI

Owns execution history trends, flaky-test signals, and recurring defect patterns. Not started in Stage 1.

## UI

Owns presentation only. It calls `http://127.0.0.1:8000` and never talks to core or later services directly.
