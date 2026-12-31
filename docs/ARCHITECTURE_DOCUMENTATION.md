# QVerity Architecture Documentation

Baseline date: 29 December 2026. Product owner: Quantum Infoway.

This document describes the architecture of the existing application that is being developed into QVerity. Source identifiers, service titles and the user interface still use the name PIOS. Related documents: [HANDOVER.md](HANDOVER.md), [API_DOCUMENTATION.md](API_DOCUMENTATION.md), [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md), [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## 1. Architectural style

QVerity currently runs as a single-user desktop web application on one Windows computer. Three local processes cooperate:

| Process | Code | Address | Role |
|---|---|---|---|
| Web UI | `apps/web` | `127.0.0.1:5173` | React single-page application served by the Vite development server |
| Gateway | `apps/gateway/app.py` | `127.0.0.1:8000` | Reverse proxy and health aggregation |
| Core | `services/core/app/main.py` | `127.0.0.1:8001` | Business logic, persistence, agents and browser execution |

The core is a modular monolith. All HTTP routes are declared in one file, `services/core/app/main.py`, and delegate to feature modules in `services/core/app/`.

## 2. System overview

```mermaid
flowchart LR
    User["User in browser"] --> Web["Web UI<br/>React + Vite :5173"]
    Web -->|"HTTP JSON"| GW["Gateway<br/>FastAPI :8000"]
    GW -->|"proxy"| Core["Core API<br/>FastAPI :8001"]
    Core --> DB[("SQLite<br/>runtime_data/pios.db")]
    Core --> FS[("Project files<br/>runtime_data/projects")]
    Core --> KR["OS credential store<br/>via keyring"]
    Core --> Agents["Agent framework"]
    Agents -.->|"optional"| Ollama["Ollama<br/>127.0.0.1:11434"]
    Core --> Runners["Node.js runner processes"]
    Runners --> PW["Playwright Chromium"]
    PW --> SUT["Application under test"]
    Core --> Sched["Flow scheduler thread"]
```

## 3. Frontend structure

The frontend lives in `apps/web/src`.

| Path | Responsibility |
|---|---|
| `main.tsx` | Mounts the React app and loads ten CSS files |
| `App.tsx` | Holds global state, switches screens, polls `/health` every 7 seconds, provides the `mutate()` helper |
| `components/Shell.tsx` | Sidebar navigation, top bar, notifications, toast messages |
| `components/*.tsx` and subfolders | Screens and panels |
| `lib/api.ts` | `request()` and `downloadFile()` wrappers around `fetch` |
| `lib/types.ts` | TypeScript shapes of API responses |
| `lib/ui.ts` | Labels, status vocabulary and profile helpers |
| `lib/activity.ts`, `lib/progress.ts` | Release verdict, activity grouping, workflow progress |
| `lib/runs.ts` | `useRunStop` hook for stopping active runs |
| `lib/testingGuide.ts` | Content of the in-app testing guide |
| `styles/` | Stylesheets. `nebula.css`, `neon.css` and `cosmos.css` define the current look. |

Navigation is state-based. `App.tsx` stores the current `Screen` value and renders the matching component. There is no URL router, so screens cannot be bookmarked and a browser refresh returns to the Dashboard. Each screen fetches its own data with `useEffect`; there is no global store or caching library.

| Screen id | Component | UI name |
|---|---|---|
| `start` | `Overview.tsx` | Dashboard |
| `dashboard` | `Dashboard.tsx` | All projects |
| `review`, `requirements`, `scenarios` | `Requirements.tsx` | Document review, Requirements, Test design |
| `cases` | `TestCases.tsx` | Run Tests |
| `explore` | `explore/ExplorePage.tsx` | Explore |
| `flows` | `EndToEndFlows.tsx` | End-to-End Flows |
| `uattest` | `uattest/UatTestingPage.tsx` | UAT Testing |
| `agents` | `Pages.tsx` `AgentsPage` | QA Agents |
| `uat` | `uat/UatPage.tsx` | UAT Results |
| `findings` | `findings/FindingsPage.tsx` | Findings |
| `release` | `Pages.tsx` `ReleasePage` | Release |
| `reports` | `Pages.tsx` `ReportsPage` | Reports |
| `evidence` | `Pages.tsx` `EvidencePage` | History |
| `setup` | `Setup.tsx` | Settings |
| `workflow` | `Workflow.tsx` | Testing guide |
| `vision`, `observability`, `knowledge` | `Vision.tsx`, `PlannedPage` | No navigation entry |

The API base address is `VITE_API_URL` when set, otherwise `http://127.0.0.1:8000` on localhost and `/gateway` on any other host. `apps/web/vite.config.ts` proxies `/gateway` to the gateway and allows `.trycloudflare.com` hosts.

## 4. Gateway and middleware

`apps/gateway/app.py` is a small FastAPI application that uses the core's Python environment.

- `GET /health` reports the combined status of gateway and core.
- Every other GET, POST, PATCH, PUT or DELETE request is forwarded to `PIOS_CORE_URL`.
- The whole request and response bodies are held in memory.
- Only the `Content-Type` request header is forwarded.
- The upstream timeout is 600 seconds.

Both gateway and core add `GZipMiddleware` (minimum 800 bytes) and `CORSMiddleware` restricted to ports 5173 and 5174 on localhost. There is no authentication, rate limiting or request logging middleware.

## 5. Backend structure

```mermaid
flowchart TB
    Main["main.py<br/>126 routes and orchestration"]
    UatApi["uat_testing_api.py<br/>48 UAT Testing routes, with uat_discovery.py and uat_build_api.py"]
    uatt["uat_testing.py"]
    subgraph Projects["Projects and documents"]
        services["services.py"]
        trace["traceability.py"]
        insights["analysis_insights.py"]
        versions["versions.py"]
        classify["classify.py"]
    end
    subgraph Cases["Test design"]
        pipeline["pipeline.py"]
        writer["case_writer.py"]
        security["security.py"]
        quality["quality.py"]
    end
    subgraph Exec["Execution"]
        live["live_runner.py"]
        auto["automation_runner.py"]
        explorer["explorer.py"]
        recorder["recorder.py"]
        session["browser_session.py"]
        control["run_control.py"]
    end
    subgraph Flows["Flows"]
        plan["scenario_plan.py"]
        ctx["flow_context.py"]
        profile["project_profile.py"]
        usability["usability.py"]
        planner["screen_planner.py"]
    end
    subgraph Results["Results"]
        inbox["findings_inbox.py"]
        reports["reports.py"]
        uat["uat_results.py"]
        modrep["module_report.py"]
    end
    subgraph AI["Agents"]
        orch["agents/orchestrator.py"]
        base["agents/base.py"]
        adapters["ai_adapters.py"]
    end
    Main --> UatApi
    UatApi --> uatt
    UatApi --> live
    uatt --> plan
    uatt --> uat
    Main --> Projects
    Main --> Cases
    Main --> Exec
    Main --> Flows
    Main --> Results
    Main --> AI
    orch --> base
    base --> adapters
    plan --> live
    trace --> insights
    services --> writer
```

Supporting modules: `config.py` (settings), `db.py` (engine and sessions), `models.py` (ORM tables), `schemas.py` (API models), `schema.py` and `migration_helpers.py` (migrations), `audit.py` (audit events), `paths.py` (file helpers), `backup.py` (backup and restore).

Business logic is split between `main.py` and the feature modules. Several workflows, including execution, flows and the Explorer, are orchestrated directly inside route handlers.

## 6. Database interaction

`db.py` creates one SQLAlchemy engine for SQLite and a `SessionFactory`. Route handlers receive a session through the `get_db` dependency and query models directly with `select()`. There is no repository layer. Commits are made by handlers and by some service functions; for example `services.create_test_cases` commits after each requirement.

Schema changes go through Alembic. `schema.migrate_database` runs at core startup. See [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md).

## 7. Request lifecycle

```mermaid
sequenceDiagram
    participant UI as React screen
    participant GW as Gateway
    participant C as Core handler
    participant S as Service module
    participant D as SQLite
    UI->>GW: fetch request
    GW->>C: forwarded request
    C->>C: validate body with Pydantic
    C->>D: load project
    C->>S: call service function
    S->>D: read and write rows
    C->>D: record audit event and commit
    C-->>GW: JSON response
    GW-->>UI: JSON response
```

## 8. AI agent execution

Agents are classes in `services/core/app/agents/`. They run synchronously inside the HTTP request that starts them. There is no queue and no autonomous agent loop.

```mermaid
flowchart TD
    A["POST /projects/:id/agents/:key/run"] --> B["orchestrator.run_*_agent"]
    B --> C["base.run_agent"]
    C --> D["build_input from database"]
    D --> E{"provider"}
    E -->|"local"| F["local_draft rules"]
    E -->|"ollama"| G["ai_adapters.complete"]
    F --> H["Strict schema validation"]
    G --> H
    H --> I["validate gate"]
    I -->|"errors"| R["agent_runs: rejected"]
    I -->|"ok"| J["drop_existing"]
    J --> K["Save raw output to evidence"]
    K --> L["Savepoint: insert agent_runs and persist"]
    L --> M["_assert_only_pending"]
    M --> N["Audit event and commit"]
    R --> N
```

- `local` is the default provider and uses deterministic rules in each agent.
- `ollama` calls a loopback Ollama server at `/api/generate`.
- Transport errors are retried once.
- Any validation error rejects the whole run.
- Output rows are always pending and must be approved by a person.

The Explorer is listed in the agent registry but is implemented separately in `explorer.py` and `api_run_explorer`.

## 9. Browser automation execution

Browser work is done by short-lived Node.js processes started from Python. They use the Playwright installation in `apps/web/node_modules` and Chromium in `.playwright-browsers`.

```mermaid
flowchart LR
    H["Core handler"] --> G["Environment and approval checks"]
    G --> L["RunRegistry lock"]
    L --> P["Python runner module"]
    P -->|"node subprocess"| J["safe_*.cjs runner"]
    J --> B["Chromium"]
    B --> T["Target website"]
    J -->|"result line on stdout"| P
    P --> E["Execution, evidence and reports"]
```

| Runner | Python side | Node side | Purpose |
|---|---|---|---|
| Smoke check | `run_test_case` | `safe_playwright_runner.cjs` | Page load and title |
| Automation script | `automation_runner.py` | Playwright CLI with a generated config | Runs an approved `.spec.ts` |
| Live QA and flows | `live_runner.py` | `safe_live_runner.cjs` | Executes a structured `LivePlan` |
| UAT Testing | `uat_testing_api.py`, `live_runner.py` | `safe_live_runner.cjs` | Executes each approved check with a `RoundContext`. `shared_browser.cjs` keeps one browser open for the run |
| UAT Testing site map | `uat_discovery.py` | `safe_site_mapper.cjs` | Read-only mapping of the website for one role at a time |
| Explorer | `explorer.py` | `safe_explorer.cjs` | Discovers and probes screens |
| Recorder | `recorder.py` | `safe_recorder.cjs` | Records a person's clicks |
| Session capture | `browser_session.py` | `safe_session_capture.cjs` | Saves a signed-in browser session |

`run_control.RunRegistry` allows one active run of each kind (`explore`, `live`, `record`, `session`) per project. It is held in process memory. Stopping writes `stop.flag` and kills the process tree after a grace period.

## 10. File and evidence storage

Files are stored on the local disk under `runtime_data/projects/<project_id>/`. Evidence files are written with `paths.write_immutable` and their SHA-256 hash is recorded in `evidence_items`. End-to-end flows, flow run reports, Explorer output and saved sessions are stored only as files. The full layout is in section 7 of [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md).

## 11. Background processes and scheduling

| Process | Location | Behaviour |
|---|---|---|
| Flow scheduler | `_flow_scheduler_loop`, `run_due_schedules` in `main.py` | Daemon thread started with the core. Every 60 seconds it runs due project schedules. Disabled with `QA_OS_FLOW_SCHEDULER=0`. |
| Session capture | `start_environment_session_capture` | One background thread per capture |
| Flow recording | `start_flow_recording` | One background thread per recording |
| UAT Testing round | `uat_testing_api.py` `work` | One background thread per running round, holding the `live` run lock |
| UAT Testing site map | `uat_discovery.py` `work` | One background thread per mapping round, holding the `live` run lock |

All other work is synchronous. No job queue, worker service or external scheduler is implemented.

## 12. Key workflows

### 12.1 Document to test result

```mermaid
flowchart LR
    A["Upload document"] --> B["Extract requirements and analysis"]
    B --> C["Review document"]
    C --> D["Approve requirements"]
    D --> E["Generate test cases"]
    E --> F["Approve test cases"]
    F --> G["Run tests"]
    G --> H["Decide findings"]
    H --> I["Reports and release readiness"]
```

### 12.2 End-to-end flow

```mermaid
flowchart TD
    S["Describe task, pick test case or record"] --> D["Draft ScenarioPlan"]
    D --> R["Review steps and checks"]
    R --> A["Approve fingerprint"]
    A --> X["Run through Live QA runner"]
    X --> O["Flow run report"]
    O --> F["Findings inbox"]
    O --> P["Repair proposal"]
    P --> D
```

### 12.3 Findings to reports

```mermaid
flowchart LR
    F1["Flow runs"] --> I["Findings inbox"]
    F2["Usability review"] --> I
    F3["Confirmed Explorer findings"] --> I
    F4["Failed test runs"] --> I
    F5["UAT imports"] --> I
    I --> D["Person decides"]
    D --> FD[("finding_decisions")]
    FD --> R["Defect, improvement, question and summary reports"]
```

## 13. Reserved and unused components

| Component | State |
|---|---|
| `services/air`, `services/mcp`, `services/oi`, `services/rag`, `services/ri`, `services/rie` | Placeholder `app.py` health stubs. Not started by `scripts/start.ps1`. |
| `packages/contracts`, `packages/domain` | Contract and identifier notes that no application code imports |
| `services/core/app/handover.py`, `apps/web/src/components/handover/HandoverPage.tsx` | Present but not connected to any route or screen |

## 14. Architectural limitations

- Single-user design with no authentication or tenant isolation.
- SQLite and local file storage tie the system to one machine.
- Long-running operations block an HTTP request for up to several minutes.
- In-memory run tracking does not survive a restart or work across processes.
- Browser runners depend on the frontend's development dependencies and the repository folder layout.
- `main.py` concentrates routing and orchestration in about 3,900 lines.
