# PIOS: Current State and Structure-Finalization Prompt

Paste everything below the line into a planning session (Cursor Plan mode, Claude Code, or a reviewer).
It describes the system as it actually exists today, so the structure can be finalized before Block 1B code starts.

---

You are reviewing the PIOS repository (Product Intelligence Operating System, a local-first QA workspace).
This session is **PLANNING ONLY**. Do not create, modify, or delete files. Do not run migrations. Do not install packages.

## 1. What PIOS is

A local QA workspace for a solo QA engineer on Windows 11. It turns a product specification (FRD) into
reviewed requirements, test scenarios, detailed test cases, an Excel export, and recorded test results,
with a human approving every step. Zero-cost runtime. Everything stays on this computer.

Product vision in one line: **Understand → Validate → Improve → Release with confidence.**

## 2. Actual stack (verified in the repository)

| Layer | What is really used | Location |
|---|---|---|
| Backend (core) | Python 3, FastAPI, SQLAlchemy 2, Pydantic 2, Alembic | `services/core/app` (port **8001**) |
| Gateway | Python FastAPI proxy | `apps/gateway/app.py` (port **8000**) |
| Frontend | React + TypeScript + Vite + Tailwind | `apps/web` (port **5173**) |
| Database | SQLite | `runtime_data/pios.db` |
| Tests | pytest (48 passing); Playwright for the browser smoke check | `services/core/tests`, `apps/web` |
| Document parsing | python-docx, openpyxl | DOCX, XLSX/XLSM, CSV, TXT, MD |
| Secrets | Windows Credential Manager via `keyring`, service name `AI QA Platform/{project_id}` | |
| AI adapter | `services/core/app/ai_adapters.py`: providers `manual` (deterministic), `ollama` (loopback only), `cli_bridge` | |
| Start / stop | `Open PIOS.bat` → `scripts/start.ps1`; `Stop PIOS.bat` | |

There is **no Node.js / Express / Zod backend**. Do not propose one.

Legacy folders `backend/` and `frontend/` are older copies. They are **not started** and must not be edited.
Other `services/*` folders (`air`, `rag`, `mcp`, `oi`, `ri`, `rie`) are Stage 2–7 placeholders and are out of scope.

## 3. Non-negotiable constraints

- Ports stay 5173 (UI), 8000 (gateway), 8001 (core).
- Keep `runtime_data` (live data). Production URLs are always blocked; only allowlisted QA/UAT URLs can be opened.
- Secrets only in Windows Credential Manager; never in code, `.env`, logs, or the database.
- No paid AI APIs; no sending client documents to any cloud model.
- No Stages 2–7 work. UI keeps the 6-step flow plus About, with Dashboard above.
- Humans approve; nothing generated is auto-confirmed.
- Commits only when asked; no AI identity or Co-authored-by / Made-with trailers in commits or PRs.

## 4. What is built and working today (Block 1A + Phase 1 polish)

**UI flow (`apps/web`)**: Dashboard · 1 Home · 2 Setup · 3 Document · 4 Requirements · 5 Scenarios · 6 Test cases · About.

| Area | Working features |
|---|---|
| Projects | Create, edit profile, archive, reset (type-name confirm), reconnect moved folders, audit list |
| Setup | QA/UAT environments with allowlist toggle, production locked, optional read-only SQLite check, login saved to Credential Manager, local health |
| Document (step 3) | Upload DOCX/XLSX/CSV/TXT/MD with SHA-256 and provenance; upload checks; review tabs Flows, Business rules, Dependencies, Risks, Questions, Gaps, Assumptions; each finding shows *What the document says / Why we flagged this / How to test it* with sheet-row or paragraph reference; resolve/reopen, edit, add, add-to-requirements; mark review complete; rebuild analysis (keeps resolved items); share/download per tab; new-version upload with version impact (use new wording / keep old) |
| Analysis engine | Deterministic, document-specific (`analysis_insights.py`, `traceability.py`), `ANALYSIS_VERSION = 4`, plain-language output, dedupe, auto-upgrade of unedited drafts |
| Requirements (step 4) | Extracted rules with priority P1–P3, actors, source reference; approve (green) / reject (red) / edit / generate; bulk approve/reject per page; filters |
| Scenarios (step 5) | Generated per approved requirement, only applicable testing types (positive, negative, boundary, logic, security, usability, accessibility, etc.); approve/reject/edit; one automated Playwright website check against allowlisted URL with screenshot evidence |
| Test cases (step 6) | Detailed steps, preconditions, test data, trace to requirement and rule; approve/reject; quality review (scores, issues, sample verdicts); manual execution PASS/FAIL/BLOCKED/SKIPPED with notes and immutable log; Excel export |
| Dashboard / Home | Real project numbers only: funnel, pass rate, release state, next action |
| Safety | Append-only `audit_events` and `evidence_items` (SQLite triggers), immutable evidence files, raw AI output stored by hash |

**Core API (port 8001)** covers: projects, environments, credentials, audit, sources, version impact,
analysis (get/put/patch/rebuild/promote), requirements (list/patch/bulk/generate), AI invoke, business rules,
test cases (list/get/patch/bulk/enrich/run/manual-run), quality, validation, QA status/run, executions, evidence, Excel export, dashboard.

**Database tables**: organizations, users, projects, environments, project_settings, source_registry,
requirements, business_rules, test_cases, executions, evidence_items, audit_events (+ alembic_version at `0001_block1_schema`).
Document analysis is stored as JSON in `project_settings`, not in its own tables.

**Real data in use**: projects *agri one* (Excel workflow, 26 modules / 108 steps) and *ooltool* (DOCX subscription FRD).
A dev validation pack exists: `agri-one-dev-validation.md` / `.docx`.

## 5. Known issues and gaps (honest list)

1. `run_qa` (`services/core/app/pipeline.py`) **auto-approves** "clear" requirements and test cases and sets `provenance="confirmed"` without a human. This conflicts with "humans approve everything".
2. `cli_bridge` defaults to the `codex` CLI, which calls a cloud model. Conflicts with zero-cost / no-cloud rules.
3. Migrations are mixed: Alembic `0001` exists, but startup also uses `create_all` and an ad-hoc `ALTER TABLE` (`ensure_details_column`).
4. No `prompt_version`, `model_version`, `provider` columns on requirements / business_rules / test_cases; AI run metadata only lives in audit events.
5. AI usage is logged as character counts, not tokens.
6. mypy is not installed or configured.
7. Two analysis paths will overlap once agents exist: deterministic findings (JSON) vs future agent findings.
8. About 70 leftover `.test-runtime-*` folders in the repo root; no nightly DB backup script.
9. `backend/` and `frontend/` duplicates can confuse coding agents.

## 6. Where we are in development

| Block | Scope | Status |
|---|---|---|
| 0 | Repo hygiene: backups, `.env.example`, CI type check, cleanup | **Partly done** (`.env.example` exists; no backup script, no mypy, test-runtime clutter) |
| 1A | Deterministic parser, approval queue, Playwright runner, full 6-step UI | **Done** |
| 1B | Two bounded AI agents (Requirement Agent, Test Design Agent) + shared runner | **Planned, not started** – structure being finalized now |
| 1C | Golden dataset and accuracy report | Not started |
| 2–6 | Context agent, semantic dedupe, healing, impact/readiness, connectors | **Out of scope** |

## 7. Proposed Block 1B structure (to finalize)

```
services/core/app/agents/
  __init__.py
  base.py                 # shared runner: one adapter call → Pydantic → validate() gate → insert pending → AgentRun + audit
  contracts.py            # Pydantic output schemas (RequirementAgentOutput, TestDesignAgentOutput), GateError, SourceRef
  requirement_agent.py    # actors, business rules, dependencies, gaps, clarification questions
  test_design_agent.py    # positive / negative / boundary / role-based cases from APPROVED rules only
  orchestrator.py         # decides sequence and units of work; agents never call each other
services/core/prompts/requirement_agent_v1.txt
services/core/prompts/test_design_agent_v1.txt
services/core/migrations/versions/0002_block1b_agents.py   # agent_runs, agent_findings, provenance columns
services/core/mypy.ini                                      # strict on app/agents
services/core/tests/{agent_fakes,test_agent_runner,test_requirement_agent,test_test_design_agent}.py
docs/contracts/agent_requirement.md
docs/contracts/agent_test_design.md
```

Modified: `models.py`, `ai_adapters.py` (add `complete()` returning raw + real Ollama token counts), `schemas.py`,
`main.py` (4 endpoints: run requirement agent, run test-design agent, list runs, human decision on a finding), `requirements.txt` (+ mypy, MIT).

Pipeline per invocation (fixed): one local model call → Pydantic parse (`extra="forbid"`) → deterministic `validate()` gate →
insert as `approval_status='pending'`, `provenance='ai_suggested'`, with `prompt_version`, `model_version`, `provider`, `agent_run_id` →
human approval in the UI. A runner guard rolls back any row not pending/ai_suggested.

Key gate rules: source_ref must be one of the references sent in that unit; quote must appear verbatim in that paragraph/row;
duplicates rejected (in-output and vs existing); labels/headings rejected; URLs, emails, secrets rejected;
test cases must link to a rule that is still approved and share its source_ref; role-based needs a role from the rule's actors;
boundary needs a numeric limit; generic steps rejected.

## 8. Decisions needed to finalize the structure

Answer each with a choice (recommendation in brackets):

1. Confirm Python + Pydantic + `agents/base.py` instead of Zod / `baseAgent.ts`. [Yes]
2. `run_qa` auto-approval: switch to propose-only in 1B, leave as is, or separate block? [Separate small block before 1B]
3. Where Requirement Agent business rules land: `requirements` (current approval queue) or `business_rules`? [`requirements`]
4. Where actors / dependencies / gaps / questions land: new `agent_findings` table or existing analysis JSON? [New table]
5. Gate failure policy: reject the whole run, or drop only bad items when under a threshold? [Whole run in 1B; revisit after real-document run]
6. `role_based`: new scenario type, or map onto existing types with role in details? [New type, UI label added later]
7. Priority and AUTO/MANUAL: model-decided or deterministic override? Does AUTO ever auto-run? [Deterministic; AUTO is a label only]
8. Provider: is Ollama installed, which model, and block `cli_bridge` for agents? [Ollama `qwen2.5:7b`; block `cli_bridge`]
9. Migrations: auto `alembic upgrade head` at startup, or manual with a startup version check? [Manual + startup check]
10. mypy scope: `app/agents` only, or all of `app`? [`app/agents` strict only]
11. Unit of work: one call per heading / sheet section within a character limit? [Yes, 6000 chars]
12. "Every rule gets positive + negative": blocking or warning? [Warning]
13. Agents vs existing deterministic analyser / generator: replace, run alongside, or on demand only? [Alongside, on demand, marked "AI suggested"]
14. Legacy `backend/` and `frontend/`: ignore, archive, or delete? [Ignore now; archive in Block 0]
15. Block 0 cleanup (backup script, test-runtime folders, mypy) before 1B? [Yes]

## 9. What I want from you in this session

1. Confirm or correct the current-state description above (flag anything that looks wrong after inspecting the repo).
2. Recommend a final answer for each decision in section 8, with one-line reasoning.
3. Produce the final Block 1B file and folder structure, migration (tables and columns), and endpoint list based on those answers.
4. List the exact order of work (Block 0 cleanup → auto-approval fix → 1B scaffold → implement → gate → real-document run).
5. List risks that remain after the decisions.

Rules: stay within Block 0, the auto-approval fix, and Block 1B. No Stages 2–7. No 8-agent framework.
If something is ambiguous, ask instead of assuming. If any part of this approach is wrong, say so and explain why.
Output the plan only and wait for approval before writing code.
