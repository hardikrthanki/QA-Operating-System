# PIOS: Product Overview, Vision, Architecture and Roadmap

Written 25 Dec 2026. Plain-English description of what we are building, how it works today, what it will do when fully developed, how it could be hosted, and how long the rest will take. Everything marked **Built** exists in the code today. Everything marked **Planned** is not built yet.

---

## 1. What we are building

**PIOS (Product Intelligence Operating System)** is a QA workspace that does most of the routine work of a software tester, while a person stays in charge of every decision.

You give PIOS either:

- **a product document** (spec, PRD, requirements sheet), or
- **the address of a test website** (QA/UAT) of an app that already exists,

and PIOS helps you go all the way from "what should this app do?" to "is it ready to release?", with evidence for every step.

It runs **on your own computer**, uses **no paid AI services**, and **never sends client documents to the cloud**.

---

## 2. Vision

> One person, with PIOS, can test a product as thoroughly as a small QA team, and every result can be trusted because it is backed by evidence and approved by a human.

Principles:

1. **The system suggests, a human decides.** Nothing becomes official until a person approves it.
2. **Evidence for everything.** Every result has screenshots, logs, the exact check and what was expected.
3. **Safe by design.** Production is blocked; test data must be marked `QA-TEST`; secrets stay in the operating system's credential store.
4. **Zero cost, local first.** Free local tools and a local AI model; nothing leaves the computer.
5. **Plain language.** Screens, reports and findings are written so a non-technical person understands them.

---

## 3. Who it is for

| User | What they get |
|---|---|
| QA engineer (main user) | Requirements, test cases, automated end-to-end flows, exploratory checks, findings and reports in one place |
| Developers | Clear defect reports with steps, expected vs actual, screenshot, environment; Jira-ready |
| Product owner | Improvement report (usability findings with evidence) |
| Client / management | Questions for the client, test summary, release readiness |

---

## 4. Capabilities

### 4.1 Built today

| Area | What it does |
|---|---|
| **Projects and paths** | Two project types: *Document project* and *Existing app*. The sidebar and the Dashboard path card follow the chosen path and show the next step. |
| **Document analysis** | Reads DOCX, Excel, CSV, TXT, Markdown. Finds business rules, dependencies, risks, open questions, gaps and assumptions, each with a quote and paragraph/row reference. **Multiple documents per project** (separate specs, or new versions with a change comparison). |
| **Requirements** | Extracts requirement lines; you approve or reject (in bulk if you like). |
| **Test design** | Writes scenario-specific test cases (positive, negative, boundary, notification, audit, security, performance… only where the rule gives a reason). You approve them. Excel export. |
| **Run Tests** | Manual run mode with keyboard shortcuts, notes, evidence; approved Playwright scripts can run automatically. |
| **Explorer (exploratory testing)** | Signs in, walks the app read-only, builds a screen map and checks every screen (see section 8). Word report. |
| **End-to-End Flows** | Describe a business task in plain words, record it in a browser, or build it from a test case. PIOS turns it into steps and checks; a person approves; PIOS runs it in a real browser with screenshots, a safety summary and a usability review. Multi-role runs in order, scheduled re-runs, run comparison. |
| **Findings inbox** | One list of failed flow steps, usability findings, confirmed explorer findings and failed test runs. Each is decided once: Defect, Improvement, Question or Not an issue. |
| **Reports** | Defect report (Word, CSV for Jira, Copy for Jira), Improvement report, Questions for the client, Test summary, Test cases workbook, Release report, Project hand-over. |
| **Release readiness** | Verdict from requirement coverage, test results and flow results; a person makes the Go / No-Go call. |
| **Dashboard** | Quality score, release readiness, a two-lane view of End-to-End Flows and Exploratory Testing & Findings, activity and insights. |
| **Agents** | 7 ready specialist agents plus the Explorer, Flow runner and Usability reviewer (section 7). |
| **Safety** | Production blocked, request guard in the browser, QA-TEST write rule, approval fingerprints, append-only audit and evidence, secrets in Windows Credential Manager, backups and restore. |

### 4.2 When fully developed (Planned)

| Area | What it will add |
|---|---|
| 14 more agents | Change impact, role & permission matrix, test data, regression selection, execution triage, clarification tracker, test quality checker, security test designer, API test engineer, database check, mobile automation (Appium), pre-scan (Semgrep, Bandit, pip-audit, Gitleaks), code scan triage (SARIF), UI/UX design reviewer |
| Knowledge and search (RAG) | Ask questions about the project and get answers with citations from documents, runs and decisions |
| Tool registry (MCP) | Agents use approved tools (browser, API client, DB reader) through one permissioned, audited gateway |
| Deeper testing | API tests, read-only database checks, mobile app tests, visual comparison, accessibility and performance trends |
| Release intelligence | Risk score per release, flaky-test detection, history and trends, sign-off workflow |
| Integrations | Jira/Azure DevOps push (after human approval), CI trigger after each build, Teams/Slack summaries |
| Multi-user hosting | Logins, roles, shared projects, server-side runners (section 11) |
| PDF reports | In addition to Word |

---

## 5. How it works (today, local)

```text
Browser (http://localhost:5173)
   │  React + TypeScript web app (apps/web)
   ▼
Gateway  127.0.0.1:8000   (apps/gateway)  – CORS, health, forwards every call to core
   ▼
Core     127.0.0.1:8001   (services/core) – the system of record
   ├── SQLite database        runtime_data/pios.db (migrations with Alembic)
   ├── Project files          runtime_data/projects/<id>/  (documents, evidence, flows, run reports, screenshots)
   ├── Windows Credential Manager (passwords, never in the database)
   ├── Playwright + Chromium  (Explorer, flow runner, recorder, automated tests)
   └── Optional local AI      Ollama on 127.0.0.1:11434 (never a cloud model)
```

A typical action, for example **Run a flow**:

1. You click **Run** in the web app.
2. The core checks the flow is approved (exact fingerprint), the website is allowed and not production, and nothing else is running.
3. The core starts a separate Node.js Playwright process with the approved steps (data only, no code).
4. The browser opens the test website, signs in, does each step, checks each expectation and takes screenshots. A request guard blocks other websites and any save that is not marked `QA-TEST`.
5. The report (immutable), screenshots and log are stored in the project folder; the Dashboard, Findings and Release update.

---

## 6. Technology

| Layer | Technology |
|---|---|
| Web app | React 18, TypeScript 5, Vite 6, Tailwind CSS 3, lucide-react icons, PIOS visual system (Nebula + Neon themes) |
| API | Python 3.11+, FastAPI 0.115, Uvicorn, Pydantic 2 |
| Database | SQLite, SQLAlchemy 2, Alembic migrations, append-only triggers for audit/evidence/agent runs |
| Documents | python-docx (Word in/out), openpyxl (Excel in/out) |
| Browser automation | Playwright 1.66 with Chromium (Node.js runners: explorer, live/flow runner, recorder, session capture) |
| Accessibility checks | axe-core (WCAG 2 A/AA) |
| Local AI (optional) | Ollama with a local model (default `qwen2.5:7b`); all agents also work with a free deterministic `local` provider |
| Secrets | Windows Credential Manager via `keyring` |
| Tests | pytest (backend), TypeScript build check, Playwright (browser) |
| Start / stop | PowerShell scripts and `Open PIOS.bat` / `Stop PIOS.bat` |

---

## 7. Agents, end to end

### 7.1 How every agent works

Every agent follows the same safe pipeline:

1. **Read** the project data it needs (read-only).
2. **Draft** its output: with the free `local` provider (rules, repeatable) or a local Ollama model.
3. **Validate** the output against a strict schema (it cannot set its own approval).
4. **Gate**: fixed rules reject the whole output if anything is wrong (quote not in the document, generic steps, URLs, secrets, duplicates…).
5. **Save as suggestions only** (pending, marked AI-suggested). A runtime guard rolls back anything else.
6. **Record** the run (append-only) with raw output stored as evidence, and an audit event.
7. **A person reviews** and approves or rejects each suggestion.

Agents never call each other directly; an orchestrator runs them in order and skips agents with nothing to do.

### 7.2 Ready agents (Built)

| Agent | Reads | Suggests |
|---|---|---|
| Requirement Analyst | One section of the document | Requirements, actors, dependencies, gaps, questions, each with a quote |
| Test Designer | Approved requirements | Test cases (positive, negative, boundary, role-based) |
| Automation Engineer | Approved test cases | Playwright script drafts (run only after a person approves) |
| Defect Manager | Failed or blocked runs | Defect drafts with severity from fixed rules |
| Coverage Validator | Approved requirements and cases | Coverage gaps (no tests, no negative test) |
| Reviewer | The whole project | Review verdict and problems to fix |
| Release Manager | Counts and results | GO / CONDITIONAL / NO_GO with blockers |

### 7.3 Testing agents (Built)

| Agent | What it does |
|---|---|
| **Explorer** | Walks the app read-only and checks each screen (section 8). |
| **Flow runner** | Runs approved end-to-end flows in a real browser with the request guard. |
| **Flow drafter** | Turns plain words into flow steps by matching names to the screen map; asks a question instead of guessing. Uses the local model only when nothing matches. |
| **Recorder** | Records a person doing a task once and turns it into a draft flow (never records passwords or OTPs). |
| **Usability reviewer** | Reads a finished run and reports friction (for example the same value typed twice), marked *observed* or *suggestion*. |

### 7.4 End-to-end agent flow

```text
Document ──► Requirement Analyst ──► (person approves) ──► Test Designer ──► (person approves)
                                                                │
Website ──► Explorer ──► screen map ──► Flow drafter / Recorder ──► (person approves flows)
                │                                                │
                ▼                                                ▼
     Explorer findings ──► (person confirms)          Flow runner + Usability reviewer
                │                                                │
                └──────────────► Findings inbox ◄────────────────┘
                                       │  (person decides: Defect / Improvement / Question / Not an issue)
                                       ▼
            Defect Manager · Coverage Validator · Reviewer · Release Manager
                                       │
                                       ▼
                     Reports  ──►  Release (person decides Go / No-Go)
```

---

## 8. Exploratory testing (Explorer), properly explained

**Goal:** find problems nobody wrote a test for, and learn the app's screens so flows can use real names.

**How a run works:**

1. **Sign in** with the website's saved sign-in, a saved login, or a demo account button.
2. **Discover screens** from the start path and optional seed paths, through links, menus and navigation buttons, up to the limits you set (max 60 screens, max 8 minutes; *Continue* picks up where it stopped).
3. **Block every save.** After sign-in, every write request is aborted, so exploring cannot change data.
4. **Check each screen** with fixed, safe probes:

| Check type | Examples |
|---|---|
| Functional | Screen loads, no error text, console errors noted |
| Integration | No server errors (5xx) while loading |
| Performance | Ready within 3 seconds; slowest data request |
| Accessibility | axe-core scan (labels, contrast, ARIA, nested controls) |
| Responsive | Fits a phone screen (390 × 844) |
| Security | Signed-out visit is sent to sign-in; security headers (CSP, HSTS, etc.) |
| Data validation | Long text is limited; HTML/script typed in is shown as text; saving an empty *New* form shows what is missing |
| Search | Search with no matches shows an empty state |

5. **Build the screen map:** headings, buttons, tabs, fields, list columns and filter choices per screen. The flow wizard and starter flows use it.
6. **Write the results:** a Word report (per screen: what was checked, expected, actual, Pass / Fail / Note, screenshots) and **pending findings**.
7. **A person confirms or dismisses** each finding on Explore. Only confirmed ones reach the Findings inbox and can become defects.

**Limits to keep in mind:** the Explorer cannot know business rules, cannot test saves (by design), and some results need a human look. In Day 1 AgriOne testing, three "validation" findings turned out to be correct app behaviour after a manual re-check. That is why confirmation is required.

---

## 9. End-to-end flows, briefly

A flow is one business task ("Admin creates a zone, a state under it, then a district"). It is stored as data (steps and checks), never as code. A person approves the exact version; any change needs a new approval. Runs can save data only on websites marked as test systems, and only records whose name contains `QA-TEST`. Each run produces a report: headline, checks per screen with screenshots, a safety summary, *since the last run*, and usability findings.

---

## 10. Safety and privacy

- Production cannot be allowlisted or run.
- Browser request guard: other sites blocked; saves only inside approved write steps and only for `QA-TEST` records.
- Approval fingerprints on flows; nothing AI-generated is executed as code.
- Secrets only in Windows Credential Manager; never in the database, logs, reports or API responses.
- Append-only audit log, evidence and agent runs; hashed evidence files.
- Local only: services listen on `127.0.0.1`.
- Backups and in-app restore (restore requires typing RESTORE).

---

## 11. Local today; how hosting would work

### 11.1 Today

Everything runs on one Windows PC for one person. Nothing is reachable from the network.

### 11.2 If we host it (Planned)

| Topic | Local today | Hosted version |
|---|---|---|
| Users | One local user | Company sign-in (SSO, for example Microsoft Entra ID), roles: admin, QA, developer, viewer |
| Database | SQLite file | PostgreSQL (managed or on a company server), same Alembic migrations |
| Files and evidence | `runtime_data` folder | Object storage (S3-compatible / Azure Blob) with retention rules |
| Secrets | Windows Credential Manager | A secrets vault (Azure Key Vault, HashiCorp Vault) |
| Browser runs | Started on the same PC | A **job queue** and separate **runner workers** (containers with Playwright), so many runs can happen in parallel |
| Local AI | Ollama on the PC | Ollama or another self-hosted model on a GPU server inside the company network. Still no client data to public AI APIs. |
| Network | Only localhost | HTTPS behind a reverse proxy; runners need network access to the QA/UAT sites (often via VPN or a private network) |
| Scheduling | Inside the core process | Dedicated scheduler service |
| Monitoring | Log files | Central logs, metrics, alerts |

**Hosting options:**

1. **Company server / on-premises VM (recommended first):** Docker Compose with web, gateway, core, PostgreSQL, a runner worker and Ollama. Simplest, keeps data inside the company.
2. **Private cloud (Azure/AWS):** containers (for example Azure Container Apps or AKS), managed PostgreSQL, Blob storage, Key Vault, a GPU VM for the model, private networking to test sites.

**What must change in the code before hosting:** user accounts and permissions on every endpoint, tenant/project isolation, moving file paths to a storage layer, moving secrets to a vault, a job queue for runs, replacing localhost-only assumptions, rate limiting, and a full security review and penetration test.

---

## 12. Estimated time to finish (maximum, generous)

Assumptions: **one developer** working full time with AI assistance, Windows-first, the same quality bar as today (tests, docs, safety), plus a review by the owner at each stage. Times are **maximums with buffer**, not promises. A team of three would need roughly 40–50% of the calendar time.

| # | Phase | What it includes | Maximum time |
|---|---|---|---|
| 0 | Stabilise what is built | Browser-verify every screen, fix flow wording issues, polish the simplified flow, finish docs | 4–6 weeks |
| 1 | Core hardening (Stage 2) | Migrations, backup/restore hardening, performance with large projects, more tests | 6–8 weeks |
| 2 | Remaining 14 agents | About 2–4 weeks each, including tests and UI | 36–48 weeks |
| 3 | Knowledge and tools (Stage 3: RAG + MCP) | Local search with citations, permissioned tool registry | 10–12 weeks |
| 4 | Requirement intelligence service (Stage 4) | Move document and test design into its own service | 8–10 weeks |
| 5 | Execution service (Stage 5) | API tests, read-only DB checks, mobile (Appium), parallel runners | 14–18 weeks |
| 6 | Release and operations intelligence (Stage 6) | Risk score, flaky tests, history and trends, sign-off | 10–12 weeks |
| 7 | Hardening (Stage 7) | Cross-service regression, security review, recovery drills, documentation | 8–10 weeks |
| 8 | Hosting and multi-user | SSO, roles, PostgreSQL, object storage, vault, job queue, deployment, penetration test | 16–20 weeks |
| | **Total (one developer, maximum)** | | **about 112–144 weeks (roughly 26–33 months)** |

Faster options:

- **Local product only (phases 0–2, 5, 7):** about 68–90 weeks maximum.
- **Hosted pilot for a small team (phases 0, 1, 8 plus the most-used agents):** about 40–52 weeks maximum.

---

## 13. Risks and assumptions

- Local AI quality depends on the PC's hardware; the free `local` provider always works but is rule-based.
- Apps with heavy OTP/SSO need a person to sign in once per session.
- Automated checks can be wrong; every reported bug needs a human re-check (this is part of the process, not a defect in PIOS).
- Hosting adds security and operations work that a local tool does not have.
- Estimates assume stable scope; new big features add time.

---

## 14. Related documents

- `docs/TESTING_GUIDE.md`: the step-by-step flow for both project types
- `docs/HANDOVER.md`: detailed current state, data model and API
- `docs/SCENARIO_PLANS.md`: end-to-end flow format and runner
- `docs/PROJECT_PATHS_PLAN.md`: the two project paths and phases
- `docs/BACKUP_AND_RESTORE.md`: backups and restore
