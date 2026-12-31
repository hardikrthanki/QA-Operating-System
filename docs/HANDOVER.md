# QVerity Technical Handover

Baseline date: 29 December 2026. Product owner: Quantum Infoway.

This is the main technical handover for QVerity. The application was built under the name PIOS, and that name remains in the source code, service titles, database file name and user interface. This document uses QVerity for the product and keeps existing identifiers where they refer to code.

| Companion document | Contents |
|---|---|
| [ARCHITECTURE_DOCUMENTATION.md](ARCHITECTURE_DOCUMENTATION.md) | Detailed architecture and workflow diagrams |
| [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md) | Tables, columns, relationships, migrations and file storage |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | Every endpoint with request and response structures |
| [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) | Feature-by-feature status matrix with source evidence |

The previous handover is preserved unchanged in [archive/HANDOVER_PIOS_PREVIOUS.md](archive/HANDOVER_PIOS_PREVIOUS.md). Several statements in it are out of date; where they differ, this document applies.

## Contents

1. Executive overview
2. Product overview
3. Current implementation status
4. Technology stack
5. Architecture
6. Module documentation
7. Database overview
8. API overview
9. AI agent architecture
10. Browser automation architecture
11. Security implementation
12. Integrations
13. Testing and quality
14. Installation and setup
15. Deployment and configuration
16. Known issues and technical debt
17. Important source-code references

## 1. Executive overview

QVerity is a quality-assurance workspace that helps a tester move from product requirements or an existing web application to test cases, test results, findings and reports. It currently runs on a single Windows computer for one user.

The core workflow is built and usable: project setup, document analysis, requirement review, test case generation, manual and automated browser testing, application exploration, end-to-end flows, UAT Testing, UAT result import, findings triage and reporting. The product follows one principle throughout: the system suggests and a person approves.

| Measure | Value |
|---|---|
| Application version | Core and gateway 0.2.0, web UI 0.1.0 |
| Core API endpoints | 155 |
| Database tables | 18 application tables (SQLite, migration `0007_uat_testing`) |
| Agents | 9 executable, 14 planned |
| Backend tests | 175 tests; see section 13 |
| Frontend build | Succeeds |
| Users and access | One local user, no authentication |
| Deployment | Local Windows processes only |

Before QVerity can be offered as a commercial SaaS product, the main gaps are authentication and multi-user access, tenant isolation, server deployment, background job processing and several data-handling defects listed in section 16.

## 2. Product overview

### 2.1 Purpose

QVerity supports QA engineers in planning, executing and reporting software testing. The repository contains no formal business requirements for QVerity as a commercial product. Product vision and hosting proposals are in `docs/PIOS_PRODUCT_OVERVIEW.md` and `docs/PIOS_PROJECT_AND_HOSTING_PLAN.md`.

### 2.2 Current capabilities

- Analyse uploaded specification documents and extract requirements.
- Generate structured test cases for approved requirements.
- Record manual test results and run browser-based automated checks.
- Explore a web application and map its screens.
- Build, approve and run end-to-end flows.
- Build, run and review UAT rounds across roles.
- Import UAT results produced outside the application.
- Triage findings into defects, improvements and questions.
- Produce Word, CSV and Excel reports and view release readiness.
- Run specialist agents that propose additional work.

### 2.3 Main user workflows

Each project follows one of two testing paths, stored in `projects.profile_json` as `testing_path`.

```mermaid
flowchart LR
    subgraph Doc["Document path"]
        D1["Upload document"] --> D2["Decide requirements"] --> D3["Approve test cases"] --> D4["Add website and explore"] --> D5["Run tests"] --> D6["Decide findings"]
    end
    subgraph App["Existing app path"]
        A1["Add test website"] --> A2["Explore the app"] --> A3["Approve flows"] --> A4["Run flows"] --> A5["Decide findings"]
    end
    D6 --> R["Reports and Release"]
    A5 --> R
```

### 2.4 Navigation

The sidebar in `apps/web/src/components/Shell.tsx` contains Dashboard, a Work group that follows the testing path and always includes UAT Testing, a Results group (UAT Results, Findings, Release, Reports, History) and Settings. Tools outside the current path, including QA Agents, are under "+ More tools". The top bar holds project search, a notification bell and the testing guide.

### 2.5 Terminology and status vocabulary

| Concept | Values |
|---|---|
| Approval | `pending`, `approved`, `rejected` (shown as Pending review, Approved, Rejected) |
| Test result | `PASS`, `FAIL`, `BLOCKED`, `SKIPPED`, `NOT_VERIFIED`; no result is shown as Not run |
| Provenance | `imported`, `ai_suggested`, `confirmed`, `edited` |
| Test case | The user-facing noun. Code still uses `scenario` in names such as `scenario_type`. |
| End-to-end flow | Stored and routed as `scenario-plans` |

Label helpers are in `apps/web/src/lib/ui.ts`. The release verdict is computed by `releaseState` in `apps/web/src/lib/activity.ts`.

### 2.6 Standing project rules

These rules were carried over from the previous handover. They come from the project owner.

1. A person approves everything. Agents write only pending, suggested rows.
2. No paid AI APIs. Client documents are not sent to cloud models.
3. Production environments stay blocked.
4. Secrets are kept only in the operating-system credential store.
5. Ports are fixed: UI 5173, gateway 8000, core 8001.
6. `runtime_data/` holds all user data and must be kept.
7. The UI uses plain language, green approve buttons and red reject buttons. The visual system is defined in `apps/web/src/styles/nebula.css` and `neon.css`.
8. Stages 2 to 7 of the staged plan start only with the owner's approval, and the plan file `C:\Users\BAPS\.cursor\plans\pios_staged_execution_f72e8764.plan.md` is read-only.
9. Commits are made only when requested.

## 3. Current implementation status

The full matrix is in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

| Area | Status |
|---|---|
| Project management | Implemented, with incomplete reset and no delete or unarchive |
| Document upload and analysis | Implemented for DOCX, Excel and text files |
| Requirement extraction and approval | Implemented |
| Test case generation | Implemented |
| Test case management | Partially Implemented: edited steps are not reflected in the detailed view |
| Manual test execution | Implemented; manual evidence download is broken |
| Automated browser testing | Implemented for Chromium; Live QA plan editing is API-only |
| Application Explorer | Implemented |
| End-to-end workflows | Implemented |
| UAT Testing | Implemented; verified on a local test site only |
| UAT result imports | Implemented |
| Findings and defect management | Partially Implemented: classification only, no defect lifecycle |
| Reports | Implemented |
| Dashboard | Implemented |
| Project settings | Implemented; parts of the test profile are API-only |
| User management | Not Found |
| Credential management | Partially Implemented: saved logins cannot be deleted |
| Multi-user hosting | Planned |

## 4. Technology stack

| Layer | Technology | Version | Source |
|---|---|---|---|
| Frontend framework | React | 18.3.1 | `apps/web/package.json` |
| Frontend language | TypeScript | 5.7.3 | `apps/web/package.json` |
| Build tool | Vite, `@vitejs/plugin-react` | 6.4.6, 4.3.4 | `apps/web/package.json` |
| Styling | Tailwind CSS, PostCSS, Autoprefixer | 3.4.17, 8.5.35, 10.4.20 | `apps/web/package.json` |
| Icons | lucide-react | 0.468.0 | `apps/web/package.json` |
| Backend framework | FastAPI, Uvicorn | 0.115.12, 0.34.2 | `services/core/requirements.txt` |
| Backend language | Python | 3.11 or newer | `scripts/setup.ps1` |
| Validation | Pydantic | 2.11.5 | `services/core/requirements.txt` |
| Database | SQLite | Bundled with Python | `services/core/app/db.py` |
| ORM and migrations | SQLAlchemy, Alembic | 2.0.41, 1.16.1 | `services/core/requirements.txt` |
| AI | Local deterministic rules; optional Ollama with `qwen2.5:1.5b` | Model configurable | `services/core/app/ai_adapters.py`, `config.py` |
| Browser automation | Playwright (`@playwright/test`), Chromium | 1.66.0 | `apps/web/package.json` |
| Accessibility scanning | axe-core | ^4.14.1 | `apps/web/package.json` |
| Documents | python-docx, openpyxl | 1.1.2, 3.1.5 | `services/core/requirements.txt` |
| HTTP client and uploads | httpx, python-multipart | 0.28.1, 0.0.20 | `services/core/requirements.txt` |
| Secret storage | keyring | 25.6.0 | `services/core/requirements.txt` |
| Testing | pytest | 8.4.0 | `services/core/requirements.txt` |
| File storage | Local file system under `runtime_data/` | n/a | `services/core/app/config.py` |
| Authentication | None | n/a | Not identified in the current codebase |
| Runtime for runners and UI | Node.js | 20 or newer | `scripts/setup.ps1` |
| Development tooling | PowerShell scripts | n/a | `scripts/` |

On the development PC used for this review, Python 3.13.9, Node.js 24.14.0 and npm 11.18.0 were installed.

## 5. Architecture

```mermaid
flowchart LR
    UI["Web UI :5173"] --> GW["Gateway :8000"]
    GW --> Core["Core API :8001"]
    Core --> DB[("SQLite")]
    Core --> Files[("Project files")]
    Core --> Keys["Credential store"]
    Core --> Run["Playwright runners"]
    Core -.-> LLM["Ollama (optional)"]
```

- The React UI calls the gateway, which proxies every request to the core API.
- The core API in `services/core/app/main.py` holds all routes and delegates to feature modules in `services/core/app/`.
- Agents run synchronously inside API requests.
- Browser work runs in Node.js child processes.
- A background thread in the core runs scheduled flows.

See [ARCHITECTURE_DOCUMENTATION.md](ARCHITECTURE_DOCUMENTATION.md) for the full description.

## 6. Module documentation

In this section `core/` means `services/core/app/` and `web/` means `apps/web/src/components/`. Endpoint paths are relative to `/projects/{project_id}` unless they start with `/projects`, `/dashboard`, `/agents` or `/backups`.

### 6.1 Project management

- **Purpose:** Organise testing work into projects.
- **Workflow:** Create a project from the Dashboard, choose whether a product document exists, then follow the path card. Edit, archive, reset or reconnect from Settings.
- **Frontend:** `web/Overview.tsx`, `web/ProjectPath.tsx`, `web/Setup.tsx`
- **Backend:** `core/services.py` (`create_project`, `update_project`, `normalize_profile`, `git_identity`), `archive_project`, `reset_project`, `reconnect_project`
- **Tables:** `organizations`, `users`, `projects`, `environments`, `test_cases`, `audit_events`
- **API:** `GET/POST /projects`, `GET/PATCH /projects/{project_id}`, `POST /archive`, `POST /reset`, `POST /reconnect`
- **Behaviour:** A new project receives six environments (Local, Dev, QA, UAT, Staging, Prod) and one pending smoke-check test case.
- **Limitations:** No delete or unarchive. Reset is incomplete (section 16).

### 6.2 Document upload and analysis

- **Purpose:** Turn a specification into reviewable findings.
- **Workflow:** Upload a file on the Document tab as a new document or a new version. Review the analysis tabs, resolve items, promote items to requirements and mark the analysis reviewed.
- **Frontend:** `web/Requirements.tsx` (`section="review"`), `web/VersionImpact.tsx`, `web/ValidationPanel.tsx`
- **Backend:** `upload_source`, `core/traceability.py`, `core/analysis_insights.py`, `core/versions.py`
- **Tables:** `source_registry`, `project_settings` (`source_analysis:<id>`, `source_diff:<id>`), `business_rules`, `requirements`
- **API:** `POST/GET /sources`, `/sources/{source_id}/analysis` (GET, PUT, PATCH), `POST .../analysis/rebuild`, `POST .../analysis/promote`, `GET .../impact`, `POST .../impact/{item_id}`, `POST .../revalidate`, `GET /business-rules`
- **Behaviour:** Accepts `.docx`, `.xlsx`, `.xlsm`, `.csv`, `.txt`, `.md` up to 20 MB. Identical files are not imported twice. The default `auto` mode compares against the most recent document. Analysis covers flows, business rules, dependencies, risks, questions, assumptions and gaps (`ANALYSIS_VERSION = 4`). Version comparison treats requirements with similarity of at least 0.6 as changed; choosing `use_new` approves the new requirement.
- **Limitations:** No PDF support. DOCX table rows are read in document order and labelled like Excel rows; analyses saved before this change include them only after a rebuild. CSV files are read as plain text here. Documents cannot be deleted. Business rules cannot be approved or edited.

### 6.3 Requirement extraction

- **Purpose:** Produce candidate requirements from documents.
- **Workflow:** Extraction happens automatically on upload. The Requirement Analyst agent can add more.
- **Frontend:** `web/Requirements.tsx`
- **Backend:** `core/services.py` `requirement_candidates` and `extract_actors`; `core/classify.py`; `core/agents/requirement_agent.py`; `ai_invoke`
- **Tables:** `requirements`
- **API:** `POST /sources`, `POST /agents/requirement/run`, `POST /ai/invoke`
- **Behaviour:** Sentences of at least 18 characters and 4 words become candidates, up to 2,000 per document, each with a Paragraph, Row or Line reference. Priority (P1 to P3) and review kind are computed when a requirement is read.
- **Limitations:** Rule-based splitting depends on clean sentence structure. Actor detection uses a fixed word list.

### 6.4 Requirement approval

- **Purpose:** Let a person decide which requirements are valid.
- **Workflow:** Approve, reject or edit requirements individually or in bulk.
- **Frontend:** `web/Requirements.tsx` (`section="requirements"`)
- **Backend:** `approve_requirement`, `bulk_decide_requirements`
- **Tables:** `requirements`, `test_cases`, `audit_events`
- **API:** `GET /requirements`, `PATCH /requirements/{requirement_id}`, `POST /requirements/bulk`
- **Behaviour:** Editing returns a requirement to pending. Rejecting a requirement rejects its test cases; moving it back to pending returns approved cases to pending. Bulk actions accept up to 500 ids.
- **Limitations:** Unknown ids in bulk requests are ignored.

### 6.5 Test case generation

- **Purpose:** Draft test cases for approved requirements.
- **Workflow:** Generate for one requirement, for all approved requirements, or through Run QA.
- **Frontend:** `web/Requirements.tsx` (`section="scenarios"`), `App.tsx` `runQa`
- **Backend:** `core/services.py` (`applicable_scenario_types`, `case_content`, `create_test_cases`), `core/case_writer.py`, `core/security.py`, `core/pipeline.py`, `core/traceability.py` (`build_case_details`, `enrich_case`)
- **Tables:** `requirements`, `test_cases`, `business_rules`
- **API:** `POST /requirements/{requirement_id}/test-cases`, `POST /requirements/generate-test-cases`, `POST /qa/run`, `POST /agents/test-design/run`
- **Behaviour:** Up to six test types per requirement are chosen from its wording. `case_writer.py` parses conditions, outcomes, actors and limits to write titles and steps, falling back to templates. Cases are de-duplicated by requirement and type. Run QA classifies pending requirements of the newest document and drafts cases for approved ones.
- **Limitations:** Generation is deterministic and English-oriented. Run QA covers only the newest document.

### 6.6 Test case management

- **Purpose:** Review, edit, assess and export test cases.
- **Workflow:** Approve or reject drafts on Test design. Assess quality and export from Run Tests.
- **Frontend:** `web/Requirements.tsx`, `web/TestCases.tsx`, `web/QualityReview.tsx`, `web/ValidationPanel.tsx`
- **Backend:** `approve_test_case`, `bulk_decide_test_cases`, `core/quality.py`, `core/traceability.py` (`validate_project`, `export_workbook`), `core/pipeline.py` `rewrite_test_cases`
- **Tables:** `test_cases`, `project_settings` (`quality_sample`)
- **API:** `GET /test-cases`, `GET/PATCH /test-cases/{test_case_id}`, `POST /test-cases/bulk`, `POST /test-cases/enrich`, `POST /test-cases/rewrite`, `GET /quality`, `POST /quality/sample`, `PATCH /quality/sample/{case_id}`, `GET /validation`, `GET /export.xlsx`
- **Behaviour:** A case can be approved only when its requirement is approved. Export includes approved cases only. Rewrite regenerates cases without results and returns them to pending.
- **Limitations:** No manual creation. Edited steps do not update the detailed steps. Rebuild details changes approved cases in place.

### 6.7 Manual test execution

- **Purpose:** Record results of tests performed by a person.
- **Workflow:** On Run Tests, select an approved case and record a result, or use Run mode with keyboard shortcuts.
- **Frontend:** `web/TestCases.tsx`, `web/RunMode.tsx`
- **Backend:** `record_manual_run`
- **Tables:** `executions`, `evidence_items`, `audit_events`
- **API:** `POST /test-cases/{test_case_id}/manual-run`, `GET /executions`, `GET /evidence/{evidence_id}/file`
- **Behaviour:** Results are PASS, FAIL, BLOCKED or SKIPPED. FAIL and BLOCKED require a note. The environment must not be production or read-only.
- **Limitations:** No attachments. The manual evidence link returns 404.

### 6.8 Automated browser testing

- **Purpose:** Execute checks in a browser.
- **Workflow:** Run the smoke check from Test design, or run an approved Playwright script or Live QA plan from Run Tests.
- **Frontend:** `web/Requirements.tsx`, `web/TestCases.tsx`, `web/AgentsPanel.tsx`
- **Backend:** `run_test_case`, `run_automated_test_case`, `run_live_checks`, `core/automation_runner.py`, `core/live_runner.py`
- **Tables:** `test_cases`, `executions`, `evidence_items`, `agent_findings`
- **API:** `POST /test-cases/{test_case_id}/run`, `POST /test-cases/{test_case_id}/automation-run`, `POST /live-run`, `POST /live-run/stop`, `GET /runs`
- **Limitations:** See section 10.

### 6.9 Application Explorer

- **Purpose:** Discover screens and find problems without test cases.
- **Workflow:** Choose a website and sign-in method, start exploring, then confirm or dismiss findings and create starter flows.
- **Frontend:** `web/explore/ExplorePage.tsx`
- **Backend:** `api_run_explorer`, `core/explorer.py`, `core/safe_explorer.cjs`, `core/screen_planner.py`
- **Tables:** `agent_runs`, `agent_findings` (kind `exploratory`), `project_settings` (`explorer_config`, `explorer_state`)
- **API:** `GET/PUT /explore/config`, `POST /agents/explorer/run`, `POST /agents/explorer/stop`, `GET /explore/{run_id}/report`, `GET /explore/{run_id}/report.docx`, `GET /explore/{run_id}/files/{name}`, `GET /scenario-plans/starters`
- **Behaviour:** Checks performance, accessibility (axe-core, WCAG 2 A/AA), responsive layout at 390x844, security, usability and validation. Up to 60 screens and 8 minutes per run. Exploration can resume.
- **Limitations:** Checks cannot be selected through the API. The request blocks until exploration ends.

### 6.10 End-to-end workflows

- **Purpose:** Test a business process across screens.
- **Workflow:** Describe a task, start from a test case or record it. Review steps and checks, approve, then run. Results appear in the Results tab.
- **Frontend:** `web/EndToEndFlows.tsx`, `web/flows/NewFlowWizard.tsx`, `web/flows/FlowReport.tsx`
- **Backend:** `core/scenario_plan.py`, `core/flow_context.py`, `core/recorder.py`, `core/usability.py`, `core/live_runner.py`, `core/project_profile.py`
- **Storage:** JSON files under `runtime_data/projects/<id>/scenario-plans/`; linked flows also write `executions` and `evidence_items`
- **API:** `/scenario-plans/*` (26 endpoints, see API documentation section 3.9)
- **Behaviour:** Drafting tries step-line parsing, then matching against explored screens, then Ollama. Approval is tied to a SHA-256 fingerprint of the plan. Runs can include a usability review, repair proposals and a comparison with the previous run.
- **Limitations:** Approved flows cannot be edited. Flows and runs can only be hidden. File-based storage is scanned in full on each read.

### 6.11 UAT result imports

- **Purpose:** Show UAT results published from UAT Testing or imported from testing done outside QVerity.
- **Workflow:** Import a results file, then review checks, roles, modules and workflow coverage.
- **Frontend:** `web/uat/UatPage.tsx`, `web/uat/UatRoles.tsx`, `web/uat/UatOverall.tsx`, `web/Overview.tsx`
- **Backend:** `core/uat_results.py`
- **Tables:** `uat_rounds`, `finding_decisions`
- **API:** `GET/POST /uat`, `GET /uat-coverage`, `GET /uat/{round_id}`, `GET /uat/{round_id}/screenshots/{name}`
- **Behaviour:** Accepts `pios-uat-results` version 1 JSON or a zip with `results.json` and PNG screenshots. Limits: 400 MB upload, 25 MB JSON, 5,000 checks, 10 MB per screenshot. A repeated `round_key` is refused. Overall coverage keeps each step's best state across rounds with the same `basis`.
- **Limitations:** Rounds cannot be removed individually. UAT results do not affect execution counts or release readiness.

### 6.12 Findings and defect management

- **Purpose:** Triage problems found during testing.
- **Workflow:** Open Findings and classify each item as Defect, Improvement, Question or Not an issue.
- **Frontend:** `web/findings/FindingsPage.tsx`
- **Backend:** `core/findings_inbox.py`, `_inbox_found`, `decide_finding`
- **Tables:** `finding_decisions`, plus `executions`, `test_cases`, `agent_findings`, `uat_rounds` as sources
- **API:** `GET /findings`, `PUT /findings/decision`
- **Behaviour:** Sources are flow runs, usability reviews, confirmed Explorer findings, failed or blocked test runs and UAT imports. Decisions keep a copy of the finding. Not an issue requires a reason.
- **Limitations:** No assignment, fix tracking or bulk decisions. Defect Manager agent output is separate.

### 6.13 Reports

- **Purpose:** Share testing outcomes.
- **Workflow:** Preview and download reports from Reports.
- **Frontend:** `web/Pages.tsx` `ReportsPage`, `web/reports/ReportsPanel.tsx`
- **Backend:** `core/reports.py`, `core/module_report.py`, `core/traceability.py` `export_workbook`
- **Tables:** `finding_decisions` and the project summary tables
- **API:** `GET /reports`, `GET /reports/{kind}`, `GET /reports/{kind}/word`, `GET /reports/{kind}/csv`, `GET /module-report.docx`, `GET /export.xlsx`
- **Behaviour:** Four reports: Defect report, Improvement report, Questions for the client and Test summary. The defect CSV uses Jira import columns. The Test summary is Word only.
- **Limitations:** No PDF export and no branding.

### 6.14 Dashboard

- **Purpose:** Show project progress and readiness.
- **Frontend:** `web/Overview.tsx`, `web/Dashboard.tsx`, `web/Pages.tsx` `ReleasePage` and `EvidencePage`
- **Backend:** `_build_project_summary`, `_project_dashboard`, `_flow_status`
- **Tables:** `projects`, `requirements`, `test_cases`, `executions`, `source_registry`, `audit_events`
- **API:** `GET /dashboard`, `GET /dashboard/projects/{project_id}`, `GET /summary`, `GET /audit`
- **Behaviour:** Execution progress counts approved cases linked to a requirement. The Release screen computes a verdict from coverage, results and approved flows.
- **Limitations:** Release readiness ignores finding decisions and UAT results. History shows the latest 50 audit events.

### 6.15 Project settings

- **Purpose:** Configure websites, environments and project behaviour.
- **Frontend:** `web/Setup.tsx`, `web/settings/Websites.tsx`, `web/settings/RequestRules.tsx`, `web/Backups.tsx`
- **Backend:** `edit_environment`, `add_environment`, `core/project_profile.py`, `core/backup.py`
- **Tables:** `projects`, `environments`, `project_settings` (`test_profile`)
- **API:** `POST /environments`, `PATCH /environments/{environment_id}`, `GET/PUT /test-profile`, `POST /test-profile/request-rules`, `/backups/*`
- **Limitations:** Several test profile fields can only be set through the API. Most project profile fields are descriptive only.

### 6.16 User and credential management

- **Purpose:** Store logins for applications under test.
- **Frontend:** `web/Setup.tsx`, `web/settings/Websites.tsx`
- **Backend:** `store_credential`, `credential_status`, `core/browser_session.py`, `core/services.py` `local_identity`
- **Tables:** `users`, `organizations`, `project_settings` (`credential_names`)
- **API:** `GET/POST /credentials`, `/environments/{environment_id}/session/*`
- **Limitations:** There is no user management. Saved logins cannot be deleted through the application.

### 6.17 QA Agents and guidance

- **QA Agents:** `web/AgentsPanel.tsx` lists agents, runs them and reviews suggestions. See section 9.
- **Guidance:** `web/ScreenGuide.tsx`, `web/Workflow.tsx`, `web/NextStep.tsx` and `apps/web/src/lib/testingGuide.ts`. `docs/TESTING_GUIDE.md` is the written version of the same steps. The guide has three paths: Existing app, Document project and UAT Testing round. On UAT Testing and UAT Results the screen Guide shows the UAT steps. The top bar is raised above the page while one of its menus is open.
- **Table headings:** column headings of tables stay visible while scrolling (`apps/web/src/styles/tables.css`, `apps/web/src/lib/stickyTables.ts`). A table wider than its space scrolls inside its own box.

### 6.18 UAT Testing

- **Purpose:** Build and run a full acceptance testing round across modules and roles inside QVerity.
- **Workflow:** Create a round and set up roles. Build a test plan from a document, map the website and confirm what each role may do. Let QVerity draft the checks, or add them by hand. Approve them and run the round. Review results that need a person, then publish to UAT Results and download reports.
- **Frontend:** `web/uattest/UatTestingPage.tsx`, `steps.tsx`, `ChecksPanel.tsx`, `PlanPanel.tsx`, `SiteMapPanel.tsx`, `BuildPanel.tsx`, `AccessPanel.tsx`, `CoveragePanel.tsx`, `CheckEditor.tsx`, `ReviewPanel.tsx`, `SetupPanels.tsx`, `types.ts`; styles in `apps/web/src/styles/uattest.css`
- **Backend:** `core/uat_testing.py`, `core/uat_testing_api.py`, `core/uat_plan.py`, `core/uat_discovery.py`, `core/uat_generate.py`, `core/uat_coverage.py`, `core/uat_build_api.py`, `core/safe_site_mapper.cjs`, `core/live_runner.py` (`RoundContext`), `core/shared_browser.cjs`, `core/safe_live_runner.cjs`
- **Tables:** `uat_test_rounds`, `uat_test_checks`, `project_settings` (`uat_roles`); publishing writes `uat_rounds`
- **Storage:** Screenshots under `runtime_data/projects/<id>/uat-testing/<round_id>/<check_id>/<attempt>/screens/`; upload files in `uat-testing/uploads/`; test plan and site map in `<round_id>/discovery/` (`plan.json`, `site-map.json`, `site-map/<role hash>.json`, the previous map in `previous-map`, and the access rules in `access.json`)
- **API:** `/uat-testing/*` (48 endpoints, see API documentation section 3.13)

**Current behaviour**

- **Layout:** The screen has four steps: Prepare (Test plan, Site map, Role access), Checks, Results (Review, Coverage) and Publish. Roles and files and Round settings are behind the Setup button. A *Next* line names one thing to do and opens it. A round opens on Review when results wait for a person, on Checks when it has checks, and otherwise on Prepare. On Checks, one Add checks menu holds every way to add checks, a form replaces the list while it is open, and checks are grouped by module with an approve button for each group.
- **Test plan:** The Test plan tab reads a project document, or uploads one as a new project document. It lists what to test (workflow steps or features with module, role, menu path and expected outcome), business rules (grouped as calculation, limit, who may do it, approval, automatic, required or condition), dependencies (what is needed first and what is affected) and gaps and questions. Extraction is local and rule-based, reusing the document analysis. Word tables and CSV columns are read. Each item shows its source line and can be accepted, rejected or edited, and items can be added by hand. Role names in the document are matched to login roles and confirmed once. `Copy for retest` copies the plan.
- **Site map:** The Site map tab signs in as each chosen role in a background thread that holds the `live` run lock. It follows menus and submenus up to three levels, tabs, lists and one sample detail page per address pattern. For each screen it records actions, row actions, list columns, forms (dialog, full page, inline or multi-step), field type, required flag, length and number limits, dropdown choices and data requests. Progress is saved after each screen, so Pause and Resume continue where it stopped. Each pass allows 600 screens and 120 minutes per role. The tab shows screens per role, a comparison across roles and anything that could not be opened.
- **Matching:** Test plan items and business rules are matched to site map screens by menu path, module and title. A person can choose a different screen or mark an item as having none.
- **Create checks for me:** Drafts checks from the site map, the test plan and the access rules. The person chooses the kinds and a depth (essential or full) and can preview the result. Every check starts as a draft and needs approval.
  - *Screen checks:* screens and tabs open, a complete entry is saved, required fields, wrong formats and limits are refused, search, filters, export, import, speed, phone size and named controls. Full depth adds unusual input, double-click on save, sorting, paging, record pages and every screen at phone size.
  - *End-to-end flows:* the document's workflow steps in order with one QA-TEST record, changing role where the document does, plus the rejection path when the document describes one.
  - *Business logic:* limits, calculations and dependencies from the document, and saved values that stay the same after a reload. A rule QVerity cannot test becomes a draft with a question that blocks approval. QVerity does not invent rules.
  - *Role access:* each confirmed rule is tested, including opening a denied screen by its address.
  - Creating again replaces only untouched drafts that QVerity wrote. Edited, approved and already run checks stay.
  - Items that need a person are listed under *Left for you* with the reason.
- **Role access:** For each screen and action the tab shows what each role could see while mapping and what the document says. The person sets Allowed or Not allowed. Results appear beside each rule after a run.
- **Coverage:** Screens, actions, tabs and fields used by finished checks, by module, with what is left. Test plan items are Tested, Failed, waiting, without a check or waiting for an answer. Checks by type and the workflow file are on the same tab.
- **Changes on the website:** Mapping again keeps the previous map and lists new, changed and removed screens with the checks that use them.

- **Roles:** Up to 40 per project. Each signs in with a saved login, a demo account, the saved browser sign-in or no sign-in. The demo sign-in button label can be set on this screen and is stored in the test profile.
- **Checks:** Each check has a title, module, role, type, expected result and step lines in the End-to-End Flows format (`docs/SCENARIO_PLANS.md`). Checks can be written from eight templates, copied from a flow or an approved test case, imported from JSON or created from a workflow step. A round holds up to 2,000 checks. A check may depend on an earlier check.
- **Approval:** Only approved checks run. Approval is tied to a SHA-256 fingerprint of the check and the sign-in of every role it uses. Checks that save data need a confirmation of their data changes. Editing a check returns it to draft and clears its result.
- **Running:** A background thread runs approved checks in order and holds the `live` run lock. Pause finishes the current check. Stop ends the current check and leaves it waiting. Resume runs the remaining checks. Failed and blocked checks, selected checks or the whole round can be rerun. One browser stays open for the run, with a separate session for each check. A failed check that saves nothing is tried once more. If it then passes, it waits for a person with a note about the first try.
- **Carried state:** The round keeps one `QA-TEST-<timestamp>` record name, the ids of records it created and saved values, so a later check can act on a record an earlier check created. Sign-ins are reused within one run through a temporary folder that is deleted afterwards.
- **Multi-role checks:** `Switch to <role>` followed by `Open` changes role inside a check. `Copy to other roles` creates copies for other roles.
- **Results:** A check with automatic expectations that passes is marked Passed. A blocked check is marked Blocked. Everything else, including failures and checks marked for review, waits for a person. Review shows evidence, captured screen content, screenshots and rule-based hints. An optional suggestion from the local Ollama model fills the form and is saved only by the person.
- **Workflow coverage:** An `.xlsx`, `.xlsm` or `.csv` file with a Step column and an Action column is read. Module sheets are preferred over an overview sheet. Each step is Done, Partly checked or Not run according to its linked checks.
- **Publishing and reports:** Publishing requires every finished check to have a result. It creates a `uat_rounds` row in the `pios-uat-results` format with up to 10 screenshots per check, so failures and improvements reach Findings. Publishing again creates a new version. A validation report and a developer action report are available as Word files. The round can be compared with another UAT Testing round or any published or imported round, showing what was fixed and what newly fails. `Copy for retest` creates a new round with the same checks and approvals and selects the original round for comparison.
- **Round settings:** Test website, scope, report summary, screen size, simulated location and notes.

**Verification:** `services/core/tests/test_uat_testing.py` (6 tests) passed against a local test site. The screen was exercised in a browser on a temporary database: roles, workflow file, checks, import, copy from a flow, copy to roles, approval, run, pause, resume, review, coverage, role access, publishing, comparison, retest copy, settings and deletion. The workflow reader found 219 steps in 26 modules in the stored AgriOne workflow workbook. `services/core/tests/test_uat_discovery.py` (4 tests) passed against a local test site. The Test plan and Site map tabs were exercised in a browser on a temporary database: creating a plan, uploading a document, confirming roles, editing, accepting, rejecting, adding an item, answering a question, mapping two roles, pausing, resuming, screen details, role comparison, matching and deletion. The plan reader found 108 workflow steps, 26 business rules, 25 dependencies and 41 gaps and questions in the stored AgriOne workflow workbook.

`services/core/tests/test_uat_build.py` (4 tests) passed against `services/core/tests/uat_sample_site.py`, a small order website with four planted faults. At full depth QVerity drafted 54 checks, ran the 51 that could be approved in about 5 minutes and found all four faults: a wrong email saved, an order above its limit saved, two orders from a double-click, and a screen a role should not open. The same screens were exercised in a browser on a temporary database: preview, draft creation, access rules, approval, a 40-check run at essential depth, coverage, review, retest copy, mapping again and phone width.

**Limitations:** Automatic checks have not been run on a real application, and their quality depends on the site map and the document. Edit forms, forms on existing records and forms without a field for the QA-TEST name are left to the person. Delete actions are not drafted. Accessibility covers named controls only, and speed is a single page-load time on the test computer. Some expectations are assumptions, such as refusing duplicate names. These checks say so, and the person decides. The plan reader relies on wording patterns and works best with step tables. The site map has not been run on a real application. It opens forms only from buttons whose labels start with words such as New, Add, Create or Edit, reads up to six forms per screen, and cannot see later steps of a multi-step form that require filled fields. Websites that load data with POST requests need those paths listed as read requests in the test profile. UAT Testing has not been run against AgriOne or another real application. Checks run one at a time. Only the latest run of each check is kept. Checks cannot be reordered. Recording steps is done in End-to-End Flows and then copied. There is one saved browser sign-in per test website. The local AI suggestion was tested only with a stand-in response.

## 7. Database overview

SQLite stores 18 application tables: `organizations`, `users`, `projects`, `environments`, `project_settings`, `source_registry`, `requirements`, `business_rules`, `test_cases`, `executions`, `evidence_items`, `audit_events`, `agent_runs`, `agent_findings`, `finding_decisions`, `uat_rounds`, `uat_test_rounds` and `uat_test_checks`.

```mermaid
erDiagram
    projects ||--o{ environments : has
    projects ||--o{ source_registry : imports
    source_registry ||--o{ requirements : yields
    requirements ||--o{ test_cases : covers
    test_cases ||--o{ executions : runs
    executions ||--o{ evidence_items : stores
    projects ||--o{ agent_runs : runs
    agent_runs ||--o{ agent_findings : proposes
    projects ||--o{ finding_decisions : decides
    projects ||--o{ uat_rounds : imports
    projects ||--o{ uat_test_rounds : tests
    uat_test_rounds ||--o{ uat_test_checks : contains
```

End-to-end flows, flow reports, Explorer output and saved browser sessions are stored as files. Details are in [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md).

## 8. API overview

The core API exposes 174 endpoints, all reachable through the gateway on port 8000. No endpoint requires authentication.

| Group | Examples |
|---|---|
| Health and backups | `GET /health`, `POST /backups` |
| Projects and dashboard | `POST /projects`, `GET /dashboard` |
| Environments and credentials | `PATCH /projects/{project_id}/environments/{environment_id}`, `POST /projects/{project_id}/credentials` |
| Documents and requirements | `POST /projects/{project_id}/sources`, `PATCH /projects/{project_id}/requirements/{requirement_id}` |
| Test cases and execution | `GET /projects/{project_id}/test-cases`, `POST /projects/{project_id}/live-run` |
| End-to-end flows | `/projects/{project_id}/scenario-plans/...` |
| Agents and Explorer | `GET /agents`, `POST /projects/{project_id}/agents/explorer/run` |
| UAT Testing | `/projects/{project_id}/uat-testing/...` |
| UAT, findings and reports | `POST /projects/{project_id}/uat`, `GET /projects/{project_id}/findings`, `GET /projects/{project_id}/reports` |

Eight endpoints are not called by the web UI. Full details and review findings are in [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## 9. AI agent architecture

### 9.1 Framework

Agents live in `services/core/app/agents/`. Each agent subclasses `BaseAgent` in `base.py` and is executed by `run_agent`. `orchestrator.py` prepares inputs and holds `AGENT_REGISTRY`. Output schemas are in `contracts.py`, and prompts are in `services/core/prompts/`.

```mermaid
flowchart LR
    A["build_input"] --> B["local_draft or Ollama"]
    B --> C["Schema validation"]
    C --> D["validate gate"]
    D -->|pass| E["drop_existing"]
    E --> F["persist pending rows"]
    D -->|fail| G["rejected run"]
```

Common behaviour:

- **Providers:** `local` (default) uses each agent's deterministic `local_draft`. `ollama` sends the rendered prompt to a loopback Ollama server through `ai_adapters.complete`.
- **Validation:** Output must match a strict Pydantic schema and pass the agent's gate. Any gate error rejects the whole run.
- **Approval:** New rows must be `pending` and, where applicable, `ai_suggested`. `_assert_only_pending` enforces this. A person approves results through `PATCH /projects/{project_id}/agent-findings/{finding_id}` or the requirement and test case endpoints.
- **Records:** Every run writes an `agent_runs` row with outcome `inserted`, `rejected` or `failed`, an `audit_events` row and a raw output file `evidence/agent-<uuid>.json`.
- **Pipeline:** `POST /projects/{project_id}/agents/pipeline/run` runs Test Designer, Coverage Validator, Automation Engineer, Defect Manager, Reviewer and Release Manager in that order.
- **UI:** `apps/web/src/components/AgentsPanel.tsx` offers a Local rules / Ollama switch.

### 9.2 Executable agents

| Agent | Class and file | Endpoint key | Records created | Status |
|---|---|---|---|---|
| Requirement Analyst | `RequirementAgent`, `requirement_agent.py` | `requirement` | `requirements`, `agent_findings` | Implemented |
| Test Designer | `TestDesignAgent`, `test_design_agent.py` | `test-design` | `test_cases` | Partially Implemented |
| Automation Engineer | `AutomationAgent`, `automation_agent.py` | `automation` | `agent_findings` (`automation`) | Implemented |
| Live QA Tester | `LiveQAAgent`, `live_qa_agent.py` | `live-qa` | `agent_findings` (`live_qa`) | Partially Implemented |
| Exploratory Tester | `explorer.py`, `api_run_explorer` | `explorer` | `agent_findings` (`exploratory`) | Implemented |
| Defect Manager | `DefectAgent`, `defect_agent.py` | `defect` | `agent_findings` (`defect`) | Partially Implemented |
| Coverage Validator | `QualityReviewAgent`, `quality_agent.py` | `quality` | `agent_findings` (`gap`, `question`) | Implemented |
| Reviewer | `ReviewAgent`, `review_agent.py` | `review` | `agent_findings` (`review`) | Implemented |
| Release Manager | `ReleaseReadinessAgent`, `release_agent.py` | `release` | `agent_findings` (`question`) | Partially Implemented |

Endpoints are `POST /projects/{project_id}/agents/<key>/run`.

#### Requirement Analyst

- **Purpose:** Propose rules, actors, dependencies, gaps and questions from a document.
- **Input:** Paragraphs of one `source_registry` document, split into section units of up to 6,000 characters.
- **Processing:** Keyword patterns detect rules, dependencies and vague terms. At most 30 rules per unit.
- **Output:** `RequirementAgentOutput`.
- **Validation:** `ACTOR_NOT_IN_QUOTE`, `DUPLICATE_IN_OUTPUT`, `EMPTY_OUTPUT`, `FORBIDDEN_CONTENT`, `QUESTION_DUPLICATES_GAP`, `QUOTE_NOT_IN_SOURCE`, `RULE_IS_LABEL`, `SOURCE_REF_UNKNOWN`.
- **Records:** `requirements` and `agent_findings` of kinds `actor`, `dependency`, `gap`, `question`.
- **Notes:** The UI starts this agent only from the Document tab with the `local` provider.

#### Test Designer

- **Purpose:** Draft test cases for approved requirements.
- **Input:** Approved requirements with a source reference, in batches of five.
- **Processing:** Template-based positive and negative cases, a boundary case when the rule contains a number, and a `role_based` case when an actor exists.
- **Output:** `TestDesignAgentOutput`.
- **Validation:** `BOUNDARY_WITHOUT_LIMIT`, `DUPLICATE_IN_OUTPUT`, `EXPECTED_EQUALS_TITLE`, `GENERIC_STEPS`, `HARDCODED_URL`, `ROLE_NOT_IN_RULE`, `RULE_NOT_APPROVED`, `RULE_NOT_IN_INPUT`, `SOURCE_REF_MISMATCH`, `TOO_MANY_PER_RULE`.
- **Records:** Pending `test_cases`.
- **Notes:** Stored details lack a version, so approving a case regenerates its steps with the standard generator. `role_based` cases are not among the standard generator's types and can be withdrawn by `prune_inapplicable_cases`.

#### Automation Engineer

- **Purpose:** Draft Playwright scripts for approved test cases.
- **Input:** Up to 25 approved cases with a valid source reference and no existing script.
- **Processing:** `automation_script.py` builds a `.spec.ts` file from case details and a shared `pios-helpers.ts`.
- **Output:** `AutomationAgentOutput`.
- **Validation:** `ARTIFICIAL_WAIT`, `CASE_NOT_APPROVED`, `CASE_NOT_IN_INPUT`, `DUPLICATE_IN_OUTPUT`, `GENERIC_SCRIPT`, `HARDCODED_SECRET`, `HARDCODED_URL`, `NOT_PLAYWRIGHT`, `NO_ASSERTION`, `SOURCE_REF_MISMATCH`.
- **Records:** `agent_findings` of kind `automation`; files in `automation/drafts/`.
- **Approval:** An approved finding enables `POST .../automation-run`.

#### Live QA Tester

- **Purpose:** Draft live browser check plans for approved test cases.
- **Input:** Up to 25 approved cases without a live plan.
- **Processing:** The local draft creates one read-only screen at a path guessed from the case text, expecting the section name.
- **Output:** `LiveQAAgentOutput`.
- **Validation:** `INVALID_LIVE_PLAN`, `UNKNOWN_TEST_CASE`.
- **Records:** `agent_findings` of kind `live_qa`.
- **Approval:** Approving copies the plan into `test_cases.details_json.live`.
- **Notes:** The registry description says the agent runs plans. Execution is a separate call to `POST /projects/{project_id}/live-run`.

#### Exploratory Tester

- **Purpose:** Explore an application and report problems.
- **Input:** An environment and Explorer settings.
- **Processing:** Rule-based browser probes in `safe_explorer.cjs`. This agent does not use `BaseAgent` or an AI provider.
- **Output:** Markdown and Word reports and `result.json`.
- **Records:** An `agent_runs` row named `explorer_agent` and `agent_findings` of kind `exploratory`.
- **Approval:** Confirmed findings enter the Findings inbox.

#### Defect Manager

- **Purpose:** Draft defect reports for failed or blocked runs.
- **Input:** Up to 20 unreported `FAIL` or `BLOCKED` executions.
- **Processing:** Builds a report from the case steps and run log with severity critical, major or minor.
- **Output:** `DefectAgentOutput`.
- **Validation:** `CASE_MISMATCH`, `DUPLICATE_IN_OUTPUT`, `EXECUTION_NOT_IN_INPUT`, `QUOTE_NOT_IN_LOG`, `SECRET_IN_DEFECT`, `SEVERITY_OVERRIDE`, `SOURCE_REF_MISMATCH`.
- **Records:** `agent_findings` of kind `defect`.
- **Notes:** These drafts are not connected to the Findings inbox or reports.

#### Coverage Validator

- **Purpose:** Check that approved requirements have test coverage.
- **Input:** Approved requirements and non-rejected test cases.
- **Processing:** Flags requirements with no cases or no negative case, up to 50 findings.
- **Output:** `QualityAgentOutput`.
- **Validation:** `DUPLICATE_IN_OUTPUT`, `EMPTY_OUTPUT`, `SOURCE_REF_UNKNOWN`.
- **Records:** `agent_findings` of kind `gap` or `question`.

#### Reviewer

- **Purpose:** Cross-check project data for inconsistencies.
- **Input:** Requirements, test cases, pending findings and the last 30 agent runs.
- **Processing:** Deterministic checks for orphaned cases, missing references, uncovered or duplicate requirements, stale AI items, open decisions and failed agent runs.
- **Output:** `ReviewAgentOutput` with verdict `PASS` or `NEEDS_WORK`.
- **Validation:** `DUPLICATE_IN_OUTPUT`, `MISSED_ISSUES`, `QUOTE_NOT_IN_SOURCE`, `SOURCE_REF_UNKNOWN`.
- **Records:** `agent_findings` of kind `review`, including a new verdict each run.

#### Release Manager

- **Purpose:** Propose a release verdict.
- **Input:** Counts of requirements, test cases, executions and pending findings.
- **Processing:** A scoring rule produces `GO`, `CONDITIONAL` or `NO_GO` and a score from 0 to 100.
- **Output:** `ReleaseAgentOutput`.
- **Validation:** `INVALID_GO_WITH_FAILURES`.
- **Records:** One new `agent_findings` row of kind `question` per run.
- **Notes:** Counts every historical execution, so an old failure that later passed still blocks. The Release screen uses a separate calculation.

### 9.3 Agents defined but not executable

Fourteen entries in `AGENT_REGISTRY` have status `planned` and no implementation or endpoint: Change Impact, Role & Permission Matrix, Test Data, Regression Selection, Execution Triage, Clarification Tracker, Test Quality Checker, Security Test Designer, API Test Engineer, Database Check, Mobile Automation (Appium), Pre-Scan Checker, Code Scan Triage and UI/UX Design Reviewer.

Some related functionality already exists outside the agent framework: version comparison (`versions.py`), quality scoring (`quality.py`) and security cases (`security.py`).

### 9.4 Other AI usage

- `POST /projects/{project_id}/ai/invoke` is an older suggestion path using `ai_adapters.invoke_with_meta` with providers `manual`, `ollama` and `cli_bridge`. The UI uses only `manual`.
- Flow drafting in `draft_scenario_plan` falls back to Ollama when no explored screen matches. `scenario_plan.plan_from_model_output` keeps only content supported by the tester's own words.
- UAT Testing review can ask Ollama for a suggested result. The suggestion is not saved automatically.

## 10. Browser automation architecture

### 10.1 Playwright setup and lifecycle

`scripts/setup.ps1` installs Playwright through the web app's dependencies and Chromium into `.playwright-browsers`. Each run starts a new Node.js process, launches Chromium, performs the work and closes the browser. Only Chromium is used.

| Execution type | Endpoint | Runner | Timeout | Run lock |
|---|---|---|---|---|
| Smoke check | `POST .../test-cases/{id}/run` | `safe_playwright_runner.cjs` | 60 s | None |
| Playwright script | `POST .../test-cases/{id}/automation-run` | Playwright CLI via `automation_runner.py` | 240 s | None |
| Live QA | `POST .../live-run` | `safe_live_runner.cjs` | 300 s per case | `live` |
| End-to-end flow | `POST .../scenario-plans/{id}/run`, `.../run-suite` | `safe_live_runner.cjs` | 300 s per flow | `live` |
| UAT Testing | `POST .../uat-testing/rounds/{id}/run` | `safe_live_runner.cjs` | 300 s per check | `live` |
| Explorer | `POST .../agents/explorer/run` | `safe_explorer.cjs` | Configured minutes + 90 s | `explore` |
| Recorder | `POST .../scenario-plans/record` | `safe_recorder.cjs` | 1 to 30 minutes | `record` |
| Session capture | `POST .../session/capture` | `safe_session_capture.cjs` | 600 s | `session` |

### 10.2 Test execution process

```mermaid
sequenceDiagram
    participant U as User
    participant C as Core API
    participant R as Runner process
    participant T as Target site
    U->>C: Start run
    C->>C: Check approval and environment
    C->>R: Start node with plan and credentials
    R->>T: Open pages and perform actions
    R-->>C: Result line and screenshots
    C->>C: Store execution and evidence
    C-->>U: Result
```

- **Smoke check:** Opens the environment URL, checks the response and title and takes a screenshot. Optionally lists tables of a configured SQLite file in read-only mode.
- **Playwright script:** Copies the approved script into a run folder, generates a Playwright config and runs it headless at 1440x900 with one worker and no retries.
- **Live QA:** Executes a structured `LivePlan` of up to 20 steps and 25 actions per step. Supported actions are click, fill, select, upload, expect_disabled, expect_enabled, press, wait, api_check, capture_text, compare, rows_check, count_rows, pick, confirm, row_click, expect_message, expect_visible, expect_hidden, remember_page, reload, download, screenshot and menu_items. Actions accept `exact`, `nth` and `optional`. `${name}` inserts a saved value. A step with `stay` continues on the current screen.

### 10.3 Workflow execution

An approved `ScenarioPlan` is compiled into a `LivePlan` by `to_live_plan`, replacing `{{record_name}}` and `{{record_code}}`. Suites run up to 20 flows in order with one shared record name. The overall result follows FAIL, BLOCKED, NOT_VERIFIED, PASS. A flow linked to a test case also records an execution.

UAT Testing compiles each check into a `LivePlan` and runs it with a `RoundContext`, which adds roles, carried record ids and values, screen size and location.

### 10.4 Authentication, OTP and SSO

- **Saved login:** `login_role` selects a credential from the OS credential store, passed to the runner as environment variables.
- **Demo account:** `demo_account` clicks a demo sign-in button whose label comes from the test profile.
- **Saved browser session:** For OTP or SSO, a person signs in once in a visible browser. The Playwright storage state is saved and reused by Live QA, flows, Explorer and the recorder when no other sign-in is chosen. Successful live runs refresh it. An expired session blocks the run.
- **UAT Testing roles:** Each role uses one of the methods above. Role credentials reach the runner in the `QA_OS_ROLE_SECRETS` environment variable. A check without a role runs signed out.

### 10.5 Evidence and history

Live runs take a full-page screenshot per step. Executions are stored in `executions` with hashed files in `evidence_items`. `executions.db_check_result` identifies the run kind: `manual_execution`, `automation_run`, `live_run` or `flow_run:<run_id>`. Flow reports are JSON files, and the UI lists the newest 100. UAT Testing keeps the latest run of each check in `uat_test_checks.run_json`.

### 10.6 Failure handling and retries

Missing Playwright, sign-in failure, timeouts and missing runner output produce `BLOCKED`. Checks without a defined expectation produce `NOT_VERIFIED`. There is no automatic retry of browser runs. Stopping writes `stop.flag`; the process tree is killed after 90 seconds for live runs or 20 seconds for other runs.

### 10.7 Scheduling

One schedule per project can rerun up to 20 approved, non-writing flows every 1 to 168 hours. The scheduler thread in the core checks every 60 seconds. A newly enabled schedule runs on the next check. If another live run is active, it tries again on the next check. Nothing runs while the core is stopped.

### 10.8 Safety restrictions and production protection

- Environments named `prod`, `production` or `live` are always read-only and cannot be allowlisted or run.
- Browser runs require an allowlisted environment with an http(s) URL.
- Steps that write data require `environments.allows_test_writes`.
- The live runner blocks requests to other origins and allows writes only during sign-in, for approved read-only POST paths, or inside a write step when the request targets a record carrying the prefix or an approved sandbox origin.
- `record_prefix` must start with `QA-TEST`.
- `env:` fill values may name only variables starting with `QA_OS_TEST_`.
- Destructive clicks are refused unless the target carries the record prefix. For a row action, the row text must carry it.
- UAT Testing adds two opt-in allowances, each approved with its check and active only inside a write step. Linked records allow a POST whose body refers only to ids this round created. A write exception allows one POST, PUT or PATCH to one exact path for one role, up to three per check. Records returned by an exception are not tracked as test records.
- The Explorer blocks non-GET requests after sign-in except approved read-only POST paths.
- The UAT Testing site mapper uses `_runnable_environment`, allows only the website and its API origin, blocks service workers and pop-ups, and after sign-in blocks every request other than GET, HEAD, OPTIONS and approved read-only POST paths. It skips sign-out and destructive menu items and records field labels and limits without field values.
- Checks created by UAT Testing follow the same write rules. Checks that submit wrong or repeated data are marked as saving data, because a faulty website may accept them. They carry the QA-TEST name and need the data change confirmation. Checks that delete records are never drafted.
- The recorder skips secret fields and blocks writes unless allowed for QA-TEST records.
- Scheduled runs never write data.

### 10.9 Limitations and execution risks

- Approved Playwright scripts run as ordinary Node.js code with all of the project's saved logins in their environment and no network guard. The script content is not hash-pinned at approval.
- The smoke check and session capture have no request guard, and the Explorer does not restrict other origins.
- `same_site` compares the last two host labels, which is too broad for domains such as `example.co.uk`.
- Production protection depends on the environment name.
- Runs other than UAT Testing are synchronous, and a suite of many flows can exceed the gateway's 600 second timeout.
- Smoke and script runs have no concurrency lock or stop control.
- Schedules of archived projects continue to run.
- Outside UAT Testing, the upload action reads from the repository's `runtime_data/qa_work/uploads` regardless of `QA_OS_RUNTIME_ROOT`. UAT Testing checks the project's upload folder first.
- In UAT Testing, related ids returned by a test-record creation (`fileAssetId`, `documentId`, `storageFileId`, `batchId`, `workflowInstanceId`, `instanceId`) are also treated as test records.
- A UAT Testing write exception lets an unmarked request through for the whole check while that role is active.

## 11. Security implementation

### 11.1 Implemented controls

| Area | Current implementation |
|---|---|
| Authentication | None. `AUTH_MODE` is read in `config.py` and not used. |
| Authorization | None. Every caller has full access. |
| User and project access | One local user created by `local_identity`. Records are scoped by `project_id` in queries. |
| Credential storage | Saved logins are stored through `keyring` under `AI QA Platform/{project_id}`. Only names are kept in the database, and secrets are never returned by the API. |
| Secret management | `normalize_profile` rejects unknown profile fields. Agent gates reject secret-like content. |
| API security | Services bind to `127.0.0.1`. CORS allows only localhost ports 5173 and 5174. |
| Input validation | Pydantic models on most endpoints. File paths are checked to stay inside project folders. |
| File uploads | Extension and size limits for documents; structured validation and PNG checks for UAT imports. UAT Testing upload files are limited to CSV, PDF, PNG, JPG, XLSX and TXT up to 10 MB. |
| Browser execution | Allowlisting, production blocking and request guards described in section 10.8. |
| AI data handling | Agents can use only local providers. |
| Audit logging | `audit_events` records most changes with actor `local-user`. |
| Integrity | Append-only triggers on `evidence_items`, `audit_events` and `agent_runs`; SHA-256 hashes for evidence files. |
| Deletion and retention | Project reset is the only bulk deletion. No retention policy exists. |

### 11.2 Security concerns

- Anyone who can reach the ports has full control. `apps/web/vite.config.ts` allows `.trycloudflare.com` hosts and proxies `/gateway`, so a tunnel exposes the whole API.
- Saved browser sessions are plain JSON files and are included in backups.
- Backups are unencrypted zip files.
- Test profile and Explorer configuration changes are not audited.
- `sqlite_db_path` and reconnect paths accept arbitrary local paths.
- The `cli_bridge` provider can send document text to an external CLI.
- CSV exports do not escape spreadsheet formulas.
- Responses expose absolute local paths.

### 11.3 Recommendations

These are recommendations and are not implemented.

- Add authentication, role-based authorization and tenant isolation before any network exposure.
- Remove the tunnel allowance or place it behind authentication.
- Encrypt saved sessions and backups.
- Sandbox Playwright script execution and pin approved script content.
- Add audit coverage for configuration changes and a data retention policy.

## 12. Integrations

### 12.1 Implemented integrations

| Provider | Purpose | Mechanism | Configuration | Location | Status |
|---|---|---|---|---|---|
| Ollama | Optional local language model | HTTP `POST /api/generate` | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | `services/core/app/ai_adapters.py` | Implemented; real model use not verified in this review |
| Playwright | Browser automation | Node.js child processes | Installed by `scripts/setup.ps1` | `services/core/app/safe_*.cjs`, `automation_runner.py` | Implemented |
| axe-core | Accessibility scanning | Script injected by the Explorer | Installed with web dependencies | `services/core/app/safe_explorer.cjs` | Implemented |
| OS credential store | Secret storage | `keyring` | Available OS keyring | `services/core/app/main.py` | Implemented |
| Git | Read branch and commit of a local repository | `git` command | Git on PATH | `services/core/app/services.py` `git_identity` | Implemented |
| External CLI | Legacy AI suggestions | Subprocess | `QA_OS_CLI_BINARY` | `services/core/app/ai_adapters.py` | Needs Verification |
| Jira | Defect export | CSV file for manual import | None | `services/core/app/reports.py` | File export only |
| Google Fonts | UI fonts | Link in page | None | `apps/web/index.html` | Implemented |

### 12.2 Planned integrations

MCP tooling, RAG retrieval, Appium, code scanners (Semgrep, Bandit, pip-audit, Gitleaks) and SARIF import are mentioned in `AGENT_REGISTRY` or `docs/architecture/` and are not implemented. GitHub and Azure Repos are descriptive profile values only.

## 13. Testing and quality

| Area | Findings |
|---|---|
| Backend tests | 175 tests in 30 `test_*.py` files in `services/core/tests`. On 30 December 2026 all of them were run: 172 passed and 3 failed. The 3 failures (two in `test_automation_runner.py`, one in `test_backup.py`) have one cause: Windows answered "Access is denied" when the test created a folder link with `mklink /J`. The same command was also refused in the temporary folder. Why it is refused was not established. Automation script runs need this link and end as BLOCKED without it. |
| Frontend tests | None. `npm run test:browser` is defined, but no test files or Playwright configuration exist. |
| Playwright usage in tests | Backend tests exercise the runners against local test pages. |
| Coverage | No coverage tooling or report is present. |
| Build | `npm run build` succeeded, with a warning about a JavaScript chunk of about 631 kB. |
| Linting | No linter or formatter configuration was found. |
| CI | None. |
| Error handling | Handlers raise `HTTPException`; `ValueError` becomes 422. The UI shows errors in a toast. |
| Logging | Python `logging` at `QA_OS_LOG_LEVEL`, written to `runtime_data/logs/` by `scripts/start.ps1`. |

`services/core/tests/conftest.py` runs tests against a temporary `.test-runtime-*` folder in the repository root and disables the scheduler. Leftover folders can be deleted. Endpoints without a direct API test are listed in section 4.5 of [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## 14. Installation and setup

### 14.1 Requirements

- Windows with PowerShell
- Python 3.11 or newer
- Node.js 20 or newer and npm
- Git (optional)
- Ollama (optional)

### 14.2 Setup

From the repository root:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
```

`scripts/setup.ps1` checks versions, creates `runtime_data`, creates `services\core\.venv`, installs `services\core\requirements.txt`, runs `npm ci` in `apps\web`, installs Chromium into `.playwright-browsers` and runs `alembic upgrade head`.

### 14.3 Environment configuration

No environment file is required. `.env.example` is a reference and is not loaded. To change a setting, set the variable in the shell before starting, for example:

```powershell
$env:OLLAMA_MODEL = "qwen2.5:7b"
.\scripts\start.ps1
```

### 14.4 Database setup

The database is created and migrated automatically. To migrate manually:

```powershell
cd services\core
.venv\Scripts\python.exe -m alembic upgrade head
```

### 14.5 AI model setup

Agents work without a model. To use Ollama, install it and pull the configured model:

```powershell
ollama pull qwen2.5:1.5b
```

Ollama must listen on a loopback address, by default `http://127.0.0.1:11434`.

### 14.6 Starting the application

Double-click `Open PIOS.bat` or run `.\scripts\start.ps1`, then open `http://localhost:5173`. Stop with `Stop PIOS.bat` or `.\scripts\stop.ps1`.

To start each process manually from the repository root, use separate terminals:

```powershell
# Backend core
cd services\core
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

```powershell
# Gateway
cd apps\gateway
..\..\services\core\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

```powershell
# Frontend
cd apps\web
npm run dev
```

Health is available at `http://127.0.0.1:8000/health`. The core does not reload automatically after code changes.

### 14.7 Tests and build

```powershell
cd services\core
.venv\Scripts\python.exe -m pytest -q
```

```powershell
cd apps\web
npm run build
```

## 15. Deployment and configuration

### 15.1 Deployment

No deployment configuration, container image or CI pipeline exists in the repository. The application is started locally by PowerShell scripts and serves the UI through the Vite development server. A hosting proposal is described in `docs/PIOS_PROJECT_AND_HOSTING_PLAN.md` and is not built.

### 15.2 Configuration variables

| Variable | Default | Effect |
|---|---|---|
| `QA_OS_RUNTIME_ROOT` | `<repo>/runtime_data` | Data folder. Set by the scripts. |
| `QA_OS_DATABASE_URL` | `sqlite:///<runtime>/pios.db` | Database URL |
| `QA_OS_LOG_LEVEL` | `INFO` | Log level |
| `QA_OS_FLOW_SCHEDULER` | `1` | `0` disables the flow scheduler |
| `QA_OS_AGENT_MAX_UNIT_CHARS` | `6000` | Requirement Analyst unit size |
| `QA_OS_AGENT_TIMEOUT_SECONDS` | `180` | Ollama timeout for agents |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama address, loopback only |
| `OLLAMA_MODEL` | `qwen2.5:1.5b` | Ollama model |
| `QA_OS_CLI_BINARY` | `codex` | Binary for the legacy CLI bridge |
| `QA_OS_CLI_TIMEOUT_SECONDS` | `120` | CLI bridge timeout |
| `PIOS_CORE_URL` | `http://127.0.0.1:8001` | Gateway target |
| `VITE_API_URL` | unset | Overrides the UI API address |
| `PLAYWRIGHT_BROWSERS_PATH` | `<repo>/.playwright-browsers` | Honoured only by session capture; other runners use the repository folder |
| `QA_OS_SESSION_HEADLESS` | unset | `1` hides the session capture browser (testing) |
| `QA_OS_RECORD_HEADLESS` | unset | `1` hides the recorder browser (testing) |
| `QA_OS_AGENT_PROVIDER` | `local` | Ineffective through the API, because request bodies default to `local` |
| `AUTH_MODE`, `QA_OS_AI_PROVIDER` | `local`, `manual` | Read but unused |
| `QA_OS_HOST`, `QA_OS_API_PORT`, `QA_OS_WEB_PORT` | in `.env.example` | Not read by the application |

`.env.example` lists `OLLAMA_MODEL=qwen2.5:7b`, while the code default is `qwen2.5:1.5b`.

### 15.3 Backup and restore

Backups are created and restored from Settings or through `/backups`. See `docs/BACKUP_AND_RESTORE.md`.

## 16. Known issues and technical debt

### 16.1 Confirmed issues

| Issue | Location |
|---|---|
| Project reset fails with HTTP 500 after a Requirement Analyst run. | `reset_project`, `agent_runs_no_update` trigger |
| Project reset leaves agent data, finding decisions, flows, Explorer output, sessions and the schedule, and removes the smoke-check case. | `reset_project` |
| Manual run evidence cannot be downloaded. | `download_evidence`, `record_manual_run` |
| Edited test case steps are not shown in Run Tests or export. | `approve_test_case` |
| Rebuild details overwrites steps of approved cases without resetting approval. | `enrich_test_cases` |
| Approving a Test Designer case replaces its steps. | `test_design_agent.py`, `enrich_case` |
| Approving a Live QA finding changes an approved case's live plan. | `api_decide_agent_finding` |
| Legacy AI test cases are de-duplicated across projects and have no requirement link. | `ai_invoke` |
| Generating flows from project cases creates duplicates on repeat. | `generate_scenarios_from_project` |
| History shows only 50 audit events. | `EvidencePage` |
| Flow run folders are created before the run lock is taken. | `run_scenario_plan`, `_run_suite` |
| The project hand-over feature is not connected. | `handover.py`, `HandoverPage.tsx` |

### 16.2 Incomplete and temporary implementations

- `organizations` and `users` are placeholders.
- `business_rules` has no approval workflow.
- `source_registry.page_count` is never populated.
- `executions.db_check_result` is reused as a run-kind marker.
- `TestDesignAgentRunIn` is reused by several agents.
- Live QA plans and several test profile fields have no UI editor.
- The Requirement Analyst cannot be run with Ollama from the UI.

### 16.3 Hardcoded values and duplicate logic

- Ports are fixed in `scripts/start.ps1` and `apps/web/vite.config.ts`.
- Domain-specific keywords such as `stripe` and `broker` appear in `services.py` and `requirement_agent.py`.
- Environment safety checks are repeated in `run_test_case`, `run_automated_test_case` and `api_run_explorer` instead of using `_runnable_environment`.
- The 20 MB upload limit is hardcoded in `upload_source` although `MAX_UPLOAD_BYTES` exists.
- Release readiness is calculated separately in the UI and in the Release Manager agent.

### 16.4 Performance and architecture concerns

- List endpoints are unbounded, and `list_executions` queries evidence per execution.
- Flow plans and runs are files that are read in full for each listing.
- Long operations block HTTP requests, and upload handlers block the event loop.
- The gateway buffers entire request bodies in memory.
- Run tracking is held in process memory.
- Absolute file paths are stored in the database.
- `main.py` contains about 3,900 lines of routing and orchestration.
- No unique database constraints prevent duplicates under concurrency.

### 16.5 Deprecated or unused code

- `services/core/prompts/automation_agent_v1.txt`
- `ApprovalUpdate` in `services/core/app/schemas.py`
- `packages/contracts` and `packages/domain`
- `services/air`, `mcp`, `oi`, `rag`, `ri`, `rie` stubs
- Screens `vision`, `observability` and `knowledge`, which have no navigation entry
- The legacy `/ai/invoke` path, still used by one button

### 16.6 Potential risks identified during review

These were identified by reading code and were not reproduced.

- GET endpoints that write data can change records unexpectedly.
- Coverage Validator reports missing negative cases where the generator intentionally omitted them.
- Concurrent requests could create duplicate rows.
- Large UAT imports held in memory by the gateway and core may exhaust memory.
- The security and execution risks in sections 10.9 and 11.2.

### 16.7 Missing automated tests

- Frontend unit and browser tests
- Direct API tests for the endpoints listed in API documentation section 4.5
- Tests against a real Ollama model

### 16.8 Planned work (not built)

The previous handover recorded these stages, each requiring owner approval: Stage 2 core hardening, Stage 3 MCP and RAG, Stage 4 AI orchestration and RIE, Stage 5 AIR execution service, Stage 6 RI and OI, Stage 7 hardening. See `docs/architecture/STAGES_2_TO_7.md`.

The UAT Testing phases planned earlier (screen checks, end-to-end flows, business logic, role access, and revalidation with coverage) are built; see section 6.18. No further UAT Testing phase is planned.

### 16.9 Decisions needed

- When to run the first UAT Testing round on AgriOne. The owner will do this.
- Whether the zero-cost, local-only AI rule remains in force for the commercial product.
- The target hosting, authentication and tenancy model.
- Whether the unconnected hand-over feature and legacy `/ai/invoke` path should be completed or removed.
- Updating `.cursor/rules/docs-with-structural-changes.mdc` and the reference in `docs/SCENARIO_PLANS.md`, which still use the previous handover's section numbers. The new equivalents are section 14 for setup, section 7 for data model, section 6 for product flow, section 8 for API and section 11 for safety.

### 16.10 Areas not confirmed in this review

- Behaviour of agents, flow drafting and UAT Testing suggestions with a real Ollama model.
- UAT Testing against a real application.
- Behaviour of the legacy `cli_bridge` provider.
- A fresh installation through `scripts/setup.ps1`. Its commands were checked against the script and configuration files.
- Test coverage percentages, because no coverage tooling is present.
- Formal business objectives for QVerity as a commercial product: Not identified in the current codebase.

## 17. Important source-code references

| Path | Contents |
|---|---|
| `services/core/app/main.py` | Most API routes, startup and scheduler |
| `services/core/app/uat_testing.py`, `uat_testing_api.py` | UAT Testing logic and routes |
| `services/core/app/uat_generate.py`, `uat_coverage.py`, `uat_build_api.py` | Draft checks, access rules, coverage and website changes |
| `services/core/tests/uat_sample_site.py` | Sample website and document for UAT Testing tests |
| `apps/web/src/components/uattest/` | UAT Testing screen |
| `services/core/app/models.py` | Database models and triggers |
| `services/core/app/schemas.py` | API request and response models |
| `services/core/app/config.py`, `db.py`, `schema.py` | Configuration, database session, migrations |
| `services/core/migrations/versions/` | Alembic revisions |
| `services/core/app/services.py`, `pipeline.py` | Projects, requirement extraction, test generation |
| `services/core/app/traceability.py`, `analysis_insights.py`, `case_writer.py`, `classify.py` | Analysis and test case content |
| `services/core/app/versions.py`, `quality.py`, `security.py` | Version impact, quality scoring, security cases |
| `services/core/app/agents/` | Agent framework and agents |
| `services/core/app/ai_adapters.py` | AI providers |
| `services/core/prompts/` | Prompt templates |
| `services/core/app/live_runner.py`, `automation_runner.py`, `explorer.py`, `recorder.py`, `browser_session.py`, `run_control.py` | Browser execution |
| `services/core/app/safe_*.cjs` | Node.js browser runners |
| `services/core/app/scenario_plan.py`, `flow_context.py`, `project_profile.py`, `usability.py`, `screen_planner.py` | Flows and test profile |
| `services/core/app/findings_inbox.py`, `reports.py`, `module_report.py`, `uat_results.py` | Findings, reports and UAT |
| `services/core/app/backup.py`, `audit.py`, `paths.py` | Backup, audit and file helpers |
| `services/core/tests/` | Backend tests |
| `apps/gateway/app.py` | Gateway |
| `apps/web/src/App.tsx`, `components/Shell.tsx` | UI state and navigation |
| `apps/web/src/lib/` | API client, types and helpers |
| `scripts/` | Setup, start and stop |

### Related documents

| Document | Content |
|---|---|
| `README.md` | Project introduction and setup |
| `docs/BACKUP_AND_RESTORE.md` | Backup and restore procedure |
| `docs/SCENARIO_PLANS.md` | End-to-end flow format |
| `docs/TESTING_GUIDE.md` | Step-by-step testing guide |
| `docs/PIOS_PRODUCT_OVERVIEW.md`, `docs/PIOS_PROJECT_AND_HOSTING_PLAN.md` | Product vision and hosting proposal |
| `docs/architecture/` | Original architecture plans and ADRs |
| `docs/design/VISUAL_SYSTEM.md` | UI design notes |
| `docs/archive/HANDOVER_PIOS_PREVIOUS.md` | Previous handover, kept for reference |

Older documents may describe earlier versions of the application.
