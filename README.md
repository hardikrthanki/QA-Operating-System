# PIOS — Stage 1 foundation

A local-first QA operating system for organizing projects, importing specifications, reviewing test scenarios, and collecting safe web smoke-test evidence. The web UI, gateway, core service, SQLite database, project files, and logs run on your Windows computer. Stage 1 does not call a paid AI service.

## Start on Windows

Install Python 3.11+, Node.js 20+, and Git. From PowerShell, open this project folder and run these commands once:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
```

Then start the platform by double-clicking **Open PIOS.bat** in this folder. That starts the local services and opens the dashboard. You can also start it from PowerShell:

```powershell
.\scripts\start.ps1
```

Open **http://localhost:5173**. Do not open `apps\web\index.html` directly; that file needs the local web server. The gateway health check is at **http://127.0.0.1:8000/health**. Core health is at **http://127.0.0.1:8001/health**. Stop the local services with **Stop PIOS.bat** or `.\scripts\stop.ps1`.

The scripts resolve their own folder, so paths with spaces work. Setup creates `services\core\.venv`, installs Python and JavaScript packages, installs the local Playwright Chromium browser into the ignored `.playwright-browsers` folder, and runs the Alembic migration. Start launches the web UI, gateway, and core in the background and writes logs under `runtime_data\logs`.

## What Block 1 includes

- A numbered dark dashboard: Home, Setup, Document, Requirements, Scenarios, Test cases, and About. Each screen shows the next job first and keeps share, health, and extra tools collapsed.
- Persistent project profiles with optional local Git repository detection, edit/archive, and safe reconnect/recovery.
- Default Local, Dev, QA, UAT, Staging, and Prod environments. Production cannot be allowlisted or run.
- Windows Credential Manager integration for project secrets. Profile fields reject credential-shaped names; secret values are never returned by API responses or stored in SQLite.
- DOCX, TXT, and Markdown import with source file hashes and paragraph/line provenance. Imported candidates remain pending for your review.
- Separate per-source analysis tabs for My understanding, business rules, dependencies, risks, open questions, and assumptions. Findings retain DOCX section/paragraph references and stay marked as draft until reviewed.
- Share and download controls on every analysis tab, including requirements and testing. Share opens the device share sheet when supported or copies that tab's Markdown to the clipboard; Download saves a `.md` file with the tab's findings and source references. Sharing is user-directed and does not publish a public link.
- Manual, local Ollama, and local CLI bridge AI adapters. AI output is schema-validated and saved as suggestions requiring human approval. Ollama is restricted to loopback addresses; the CLI runs without a shell in read-only mode. Generated text is never executed as code.
- Deduplicated manual scenarios for each approved requirement. Functional coverage is always created; negative, boundary, logic, performance, security, usability, responsive, accessibility, navigation, and non-functional tests are added only when the rule’s functionality needs them. Duplicate rules in the same section are rejected. Requirements and cases carry P1/P2/P3 priority. One fixed, safe AUTO page-load smoke test is kept per project.
- A local QA run that rejects headings and labels, accepts clear sourced rules, generates and validates scenarios, and leaves only uncertain requirements, open questions, and failed checks for human review.
- Post-upload validation and traceability from source paragraph to analysis tabs, requirements, scenarios, and detailed test cases. Approved scenarios become scenario-specific test cases. Excel export is one readable Test cases sheet with a scenario-specific ID and all steps in one column. Analysis tabs stay in the portal.
- A fixed Playwright runner that requires an approved AUTO case and an explicitly allowlisted non-production environment. It checks the HTTP response and page title, captures a screenshot, and records a read-only SQLite table check when one is configured.
- Hashed, append-only evidence and audit rows in SQLite; files are created without overwriting existing evidence.

## Architecture

```text
apps/web/       React + TypeScript + Vite dashboard
apps/gateway/   Public API on port 8000
services/core/  System of record on port 8001
services/mcp|rag|rie|air|ri|oi/  Reserved health stubs for later stages
packages/       Shared contracts and identifiers
runtime_data/   ignored local data (created at runtime)
  pios.db
  projects/<project UUID>/{specs,scripts,evidence}/
  logs/
scripts/        PowerShell setup, start, and stop
```

SQLAlchemy is the replaceable data-access layer. SQLite is used by default and needs no separate database service. Set `QA_OS_DATABASE_URL` to a compatible PostgreSQL URL when a PostgreSQL adapter/driver and deployment configuration are added.

## Environment setup

Copy `.env.example` to `.env` only if you want to keep a local settings reference. The application does not currently load `.env` automatically; PowerShell startup scripts set the runtime data folder. Never commit a real `.env` file. Optional settings are listed in `.env.example`:

- `QA_OS_RUNTIME_ROOT`: alternate local data folder.
- `QA_OS_DATABASE_URL`: SQLAlchemy database URL.
- `QA_OS_AI_PROVIDER`: manual by default.
- `OLLAMA_BASE_URL` and `OLLAMA_MODEL`: Ollama on loopback only.
- `QA_OS_CLI_BINARY`: local CLI executable for the optional bridge.

Do not enter production URLs as test targets. Do not add credentials to repository URLs, environment URLs, or project profile JSON. Save credentials through Credential Manager on the Project setup screen.

## Tests and build

```powershell
& .\services\core\.venv\Scripts\python.exe -m pytest .\services\core\tests -v
Set-Location .\apps\web
npm run build
```

The pytest suite exercises validation and project management, project and requirement API flows, persistent storage/reconnect, production protections, secret handling, and a real Playwright evidence run when Chromium is installed. Frontend verification uses TypeScript checks and a Vite production build.

## Safety and known limitations

- This is a single-user local development foundation, not an internet-facing multi-user service. Do not expose its ports publicly.
- No production connections, destructive database operations, or external repository changes are made by the platform.
- Only the fixed Playwright page-load smoke runner is automated. Requirement-derived cases are manual and AI-generated cases are never executed as code.
- SQLite state inspection is read-only and lists table names only. A database check says `not_configured` until a SQLite path is configured for an environment.
- DOCX page numbers are not reliably available from the document source, so source references use paragraph/heading labels. Plain text uses line numbers.
- Credential Manager availability depends on a usable Windows keyring backend. If unavailable, the UI reports this and disables saving secrets.
- AI adapters are optional. The manual adapter creates conservative drafts; Ollama and CLI bridge need their own local tools installed.
- PostgreSQL, app login, requirement traceability analysis, mobile testing, API/Postman automation, remote integrations, advanced reporting, and production deployment are later work.

## Block 1 completion report

Block 1 implementation has been prepared with the local monolith, project lifecycle, environment and credential safety gates, source import/review, schema-validated AI adapter boundary, safe Playwright runner, and two-screen UI. Verification results are recorded in `docs/MILESTONE-1.md` after the automated checks run in the target Windows environment.
