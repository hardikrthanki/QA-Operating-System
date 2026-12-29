# Architecture and trust boundaries

## Local services

Vite serves the React UI on `127.0.0.1:5173`. The gateway is the public API on `127.0.0.1:8000` and forwards project routes to core on `127.0.0.1:8001`. Core uses Pydantic validation, SQLAlchemy, and Alembic. Project source documents, generated safe runner scripts, screenshots, and logs live under `runtime_data/projects/<project UUID>`.

All processes bind to loopback. PIOS is a personal local tool and has no login or remote hosting controls in Stage 1.

Later services are reserved on ports 8002–8007 and are not started by `scripts/start.ps1`.

## Data and credentials

SQLite is the default because it is bundled with Python, persists to one local file, and needs no database server. Core owns `runtime_data/pios.db`. An organization and local user are seeded on first project creation.

Secrets are saved using `keyring` to the operating system's credential store. SQLite stores only credential labels. The API never returns retrieved secret values. Evidence and audit tables have SQLite triggers that reject updates and deletes; each evidence file is created without overwrite and recorded with a SHA-256 digest.

Source analysis is validated with Pydantic and stored per imported source in the existing `project_settings` table. The API verifies the project, source ID, filename, and SHA-256 before saving. Analysis remains a draft until a human reviews it.

## Execution gate

Execution requires an existing project, an approved AUTO test case, an environment with an HTTP(S) URL, an explicit allowlist, and an environment that is not Prod/Production/Live and not read-only. The runner is a fixed source-controlled JavaScript file. AI output is never interpreted or executed. The runner performs a page-load/title assertion and screenshot capture only. Database inspection opens SQLite in read-only mode and queries table names.

## Future boundaries

MCP, RAG, RIE, AIR, RI, and OI stay behind the gateway. Original requirements, code, test records, and execution evidence remain authoritative. See `docs/architecture/` for the Stage 0 contracts.
