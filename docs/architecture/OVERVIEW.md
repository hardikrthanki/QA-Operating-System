# PIOS architecture overview

PIOS is a local-first personal QA operating system. The 19 December 2026 execution plan makes microservices, MCP, and RAG foundational. This document records the Stage 0 blueprint used for the Stage 1 foundation.

## Product shape

The browser talks only to the gateway. The gateway is the single public API on `127.0.0.1:8000`. Each service owns one boundary and binds to loopback.

| Process | Port | Stage 1 role |
| --- | --- | --- |
| Web UI | 5173 | Overview and Requirements screens |
| Gateway | 8000 | CORS, routing, aggregated health |
| Core | 8001 | Projects, secrets labels, sources, current QA flows, evidence, audit |
| MCP | 8002 | Reserved stub until Stage 3 |
| RAG | 8003 | Reserved stub until Stage 3 |
| RIE | 8004 | Reserved stub until Stage 4 |
| AIR | 8005 | Reserved stub until Stage 5 |
| RI | 8006 | Reserved stub until Stage 6 |
| OI | 8007 | Reserved stub until Stage 6 |

Stage 1 starts only the web UI, gateway, and core. Later services stay as health stubs and are not launched by `scripts/start.ps1`.

## Why these boundaries

Services follow ownership, not individual features. Core is the system of record. RAG never becomes source truth. AIR writes execution artifacts and registers immutable evidence with core. MCP tools cannot change project data unless a later policy allows it and the action is audited.

## Current capability placement

Block 1 already includes project management, credential labels, source import, analysis review, requirement approval, test design, a gated Playwright smoke runner, evidence, and audit. Those APIs stay in core during Stage 1 so the live `ooltool` project keeps working. Stages 4 and 5 move requirement intelligence and execution into RIE and AIR.

## Local operating rules

- Bind every process to `127.0.0.1`.
- Keep `runtime_data/` as the local data root.
- Do not call paid AI APIs.
- Do not expose these ports beyond this computer.
- Original specs, code, test records, and execution evidence remain authoritative.
