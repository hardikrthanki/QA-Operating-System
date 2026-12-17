# Architecture and trust boundaries

## Local monolith

Vite serves the React UI on `127.0.0.1:5173`. FastAPI serves the JSON API on `127.0.0.1:8000`. The API uses Pydantic request/response validation and SQLAlchemy models. Alembic owns the SQLite schema migration. Project source documents, generated safe runner scripts, screenshots, and logs live under `runtime_data/projects/<project UUID>`.

The UI and API bind to loopback. The platform is a personal local tool and has no login or remote hosting controls in Block 1.

## Data and credentials

SQLite is the default because it is bundled with Python, persists to one local file, and needs no database server. SQLAlchemy sits between routes and tables so a PostgreSQL URL can be added later. An organization and local user are seeded on first project creation to preserve future ownership keys.

Secrets are saved using `keyring` to the operating system's credential store. SQLite stores only credential labels. The API never returns retrieved secret values. Evidence and audit tables have SQLite triggers that reject updates and deletes; each evidence file is created without overwrite and recorded with a SHA-256 digest.

## Execution gate

Execution requires all of these: an existing project, an approved AUTO test case, an environment with an HTTP(S) URL, an explicit allowlist, and an environment not named Prod/Production/Live and not read-only. The runner is a fixed source-controlled JavaScript file. AI output is never interpreted or executed. The runner performs a page-load/title assertion and screenshot capture only. Database inspection opens SQLite in read-only mode and queries table names.

## Future boundaries

AI providers receive a versioned prompt and must return a Pydantic-validated JSON shape. The CLI bridge uses `subprocess` without a shell and read-only sandbox flags. Ollama must point to loopback. Repository discovery runs local `git` read commands only. Later modules can add API, database, mobile, and external tracker adapters behind service interfaces without embedding credentials in project profiles.
