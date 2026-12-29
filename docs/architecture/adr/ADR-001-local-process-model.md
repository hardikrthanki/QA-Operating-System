# ADR-001: Local process model

## Decision

Run PIOS as separate local processes on loopback. The UI stays on port 5173. The gateway stays on port 8000. Core listens on 8001.

## Why

The execution plan requires a microservices foundation. A gateway keeps the current UI origin and lets later services appear without changing the browser contract.

## Consequence

`scripts/start.ps1` must start web, gateway, and core. A single FastAPI process is no longer the public API.
