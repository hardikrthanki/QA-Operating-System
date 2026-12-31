# PIOS: Project Overview, Vision and Multi-User Hosting Plan

Prepared 29 December 2026.

This document describes PIOS as it stands today, where it is heading, the technology it uses, and what is needed to host it on a web server for several people in one company.

Labels used throughout:

- **Built:** exists in the code today.
- **Planned:** part of the product direction and not built yet.
- **Proposed:** a recommendation in this document that still needs a decision.

---

## 1. Summary

PIOS (Personal Intelligence Operating System) is a QA workspace that helps a tester go from a product document or an existing web application to a release decision backed by evidence. It analyses documents, drafts requirements and test cases, explores a test website, runs approved end-to-end flows, collects findings and produces reports.

Today PIOS runs on one Windows computer for one person. It has no sign-in, stores its data in a local SQLite file and a local folder, and keeps passwords in Windows Credential Manager.

To share PIOS with a company team, it needs user accounts and permissions, a server database, shared file storage, a secrets vault, background workers for test runs, and proper hosting, monitoring and security controls. The recommended path is a private pilot on a company server, followed by the full automation features.

---

## 2. What PIOS is and the vision

### 2.1 The problem

QA work is spread across documents, spreadsheets, test scripts, screenshots and reports. Testers spend a lot of time turning requirements into test cases, repeating the same flows and writing up results. Evidence is often hard to trace back to the requirement it supports.

### 2.2 The product

PIOS brings that work into one place. A project starts in one of two ways:

- **Document project:** upload a product specification, requirements sheet or workflow workbook.
- **Existing app:** give the address of a QA or UAT website and let PIOS explore it.

From either start, PIOS helps the tester decide what to test, run the tests, review what was found and judge whether the product is ready.

### 2.3 Vision

A tester using PIOS can cover a product as thoroughly as a small QA team, and every result can be trusted because it has evidence and a person approved it.

In the company version, the same workspace is shared by QA, developers, product owners and management. Each person sees the projects and actions that belong to their role.

### 2.4 Principles

1. **The system suggests, a person decides.** Generated requirements, test cases, flows and findings stay pending until someone approves them.
2. **Evidence for every result.** Results carry steps, expected and actual outcomes, logs and screenshots.
3. **Safe by design.** Production is blocked, and automated saves are limited to marked test records on test websites.
4. **Private and low cost.** Agents use free local rules or a self-hosted AI model. Client documents are not sent to public AI services.
5. **Plain language.** Screens and reports are written for people outside engineering as well as for testers.

### 2.5 Who uses it

| User | What they get |
|---|---|
| QA engineer | Requirements, test cases, exploration, end-to-end flows, UAT results and findings in one workspace |
| QA lead | Coverage, quality trends, approvals and release readiness |
| Developer | Defect reports with steps, expected and actual results, and screenshots |
| Product owner | Improvement suggestions and open questions |
| Client or management | Test summary, coverage and release status |

---

## 3. Current situation

| Item | Status on 29 December 2026 |
|---|---|
| Deployment | One Windows 11 computer, reachable only from that computer |
| Users | One local user, no sign-in |
| Plan stage | Stages 0 and 1 are done. Stages 2 to 7 have not started and need approval. |
| Agents | 9 ready, 14 planned |
| API | About 126 endpoints in the core service |
| Database | SQLite, schema revision `0006_uat_rounds` |
| Code size | About 16,700 lines in the core service and 7,700 lines of TypeScript in the web app |
| Tests | 27 backend test files, a TypeScript build check and Playwright browser tests |
| AI | Free rule-based provider by default. Ollama is supported but optional. |
| Projects in use | Agri one and ooltool |
| Stored project files | About 163 MB |

### 3.1 Real use so far

Agri one holds two imported UAT rounds from testing on 28 and 29 December 2026: an Admin round with 631 checks and a role-wise round with 240 checks. PIOS shows these results by role and module, combines their workflow coverage, and sends the issues to the Findings inbox for a decision.

Earlier Explorer and end-to-end flow results for Agri one were removed on 29 December because they were not accurate enough. This is a reminder that automated findings need a human check and that the Explorer and flow runner need further tuning.

---

## 4. What PIOS does today (Built)

### 4.1 Projects and guidance

- Create projects on the document path or the existing-app path, and switch paths later without losing data.
- The Dashboard path card shows each step, ticks off finished steps and offers the next action.
- A Guide on each screen and a full Testing guide explain what to do.
- An all-projects view compares projects side by side.

### 4.2 Document analysis and requirements

- Reads Word (DOCX), Excel (XLSX, XLSM), CSV, text and Markdown files up to 20 MB.
- Supports several documents in one project, and compares a new version of a document with the old one.
- Finds business rules, dependencies, risks, open questions, gaps and assumptions, each with a quote and a reference to its paragraph or row.
- Extracts requirements for a person to edit, approve or reject, one at a time or in bulk.

### 4.3 Test design

- Drafts test cases from approved requirements with a clear title, steps and expected results.
- Adds negative, boundary, notification, audit, concurrency, security and performance cases only when the requirement gives a reason.
- Scores test case quality, shows a coverage matrix and supports sample review.
- Exports test cases to Excel.

### 4.4 Running tests

- Records manual results as Passed, Failed, Blocked or Skipped, with notes and evidence.
- Run mode shows one test case at a time and accepts keyboard shortcuts.
- Runs approved Playwright scripts and Live QA checks against allowed test websites.
- Keeps the history of each run with its log and evidence.

### 4.5 Explorer

- Signs in to a test website and walks through its screens without saving anything.
- Checks loading, server errors, speed, accessibility, phone layout, security headers, input handling and search.
- Builds a map of screens, buttons, fields, columns and filters that later flows can use.
- Produces a Word report and findings that a person must confirm.

### 4.6 End-to-end flows

- Creates a flow from a plain-language description, a browser recording, an approved test case or a starter flow from the screen map.
- Stores flows as structured steps and checks. A person approves the exact version before it can run.
- Runs the flow in a real browser and reports each check with screenshots and a safety summary.
- Supports several roles in sequence, scheduled reruns of read-only flows, comparison with the previous run and a usability review.
- Allows saves only on websites marked as test systems and only for records named with `QA-TEST`.

### 4.7 UAT results

- Imports results from testing done outside PIOS, including screenshots.
- Shows checks, results by role, results by module, workflow coverage, questions and notes, and a comparison of rounds.
- Combines workflow coverage across rounds in charts on the Dashboard.
- Sends bugs, improvements, observations and questions to Findings.
- Keeps imported UAT results separate from the quality score and release readiness.

### 4.8 Findings

- Collects findings from UAT results, flow runs, usability reviews, confirmed Explorer findings and failed test runs.
- A person decides each one as Defect, Improvement, Question or Not an issue.
- Filters by source, suggestion, UAT round and role.

### 4.9 Reports and release

- Defect report in Word or Jira-ready CSV, with a Copy for Jira action.
- Improvement report, questions for the client and a test summary.
- Test case workbook, release report and a one-page project handover.
- Release readiness based on requirements, test coverage, test results and flow results. A person makes the final Go or No-Go decision.

### 4.10 Dashboard, history and settings

- Quality score, 30-day run trend, release readiness, flow and exploration status, recent activity and insights.
- A permanent history of uploads, decisions and runs.
- Test website setup with saved logins or a saved browser sign-in for OTP and SSO sites.
- Backup, verification and restore of all PIOS data.

---

## 5. Agents

### 5.1 How agents work

1. The agent reads the project data it needs.
2. It drafts output with the rule-based provider or a local Ollama model.
3. The output is checked against a strict format and fixed quality rules.
4. Accepted output is saved only as a pending suggestion.
5. The run and its raw output are recorded permanently.
6. A person approves or rejects each suggestion.

### 5.2 Ready agents (Built)

| Agent | What it does |
|---|---|
| Requirement Analyst | Proposes requirements, actors, dependencies, gaps and questions from a document |
| Test Designer | Turns approved requirements into test cases |
| Automation Engineer | Drafts Playwright scripts for approved test cases |
| Live QA Tester | Drafts module-wise browser checks and runs approved ones on test websites |
| Exploratory Tester | Explores the application read-only and reports possible problems |
| Defect Manager | Drafts a defect for each failed or blocked run |
| Coverage Validator | Finds approved requirements without tests or without a negative test |
| Reviewer | Checks the project for broken links, stale items, duplicates and open decisions |
| Release Manager | Proposes Go, Conditional or No-Go with the blockers |

### 5.3 Planned agents

| Agent | What it will do |
|---|---|
| Change Impact | List the requirements, test cases and scripts affected by a new document version |
| Role & Permission Matrix | Build a role-by-action grid and flag missing role tests |
| Test Data | Propose valid, invalid and boundary data sets |
| Regression Selection | Pick the smallest set of tests to rerun after a change |
| Execution Triage | Group failures by cause and flag flaky tests |
| Clarification Tracker | Track client questions and feed answers back into requirements |
| Test Quality Checker | Score test cases for vague results, missing data and duplicates |
| Security Test Designer | Generate security test cases from requirements |
| API Test Engineer | Turn approved cases into API checks |
| Database Check | Write read-only database checks for test cases |
| Mobile Automation (Appium) | Draft mobile checks for devices or emulators |
| Pre-Scan Checker | Run free code and dependency scanners |
| Code Scan Triage | Import scan reports and track fixes |
| UI/UX Design Reviewer | Check screens against the intended design |

---

## 6. What PIOS will do when fully developed (Planned)

| Area | Future capability |
|---|---|
| Stronger core | Hardened identity, versioning, evidence, audit and recovery |
| RAG (knowledge search) | Ask questions about a project and get answers that cite documents, runs and decisions |
| MCP (tool registry) | Agents use approved tools through one permissioned and audited gateway |
| Requirement intelligence | A dedicated service for document analysis and test design |
| Execution service | A dedicated service for browser, API, read-only database and mobile tests |
| Release intelligence | Risk score per release, flaky-test detection, quality history and sign-off |
| Integrations | Send approved defects to Jira or Azure DevOps, start runs after a build, and post summaries to Teams or Slack |
| Team use | Sign-in, roles, shared projects and server-side test runners |
| Reporting | PDF reports alongside Word, Excel and CSV |

The staged plan is: Stage 2 core hardening, Stage 3 MCP and RAG, Stage 4 requirement intelligence, Stage 5 execution, Stage 6 release and operations intelligence, and Stage 7 hardening.

### 6.1 MCP: controlled tools for agents

MCP (Model Context Protocol) is a standard way for AI agents to use tools. In PIOS, an MCP service will give agents one controlled entry point to tools such as the browser runner, an API client or a read-only database reader.

- Each tool is registered with a name, a purpose and a permission level.
- Every tool is blocked until it is explicitly allowed.
- Each tool run is recorded in the audit history with who ran it, which tool, which project and when.
- Tools cannot read stored secrets unless an approved policy allows it, and they cannot run against production.

### 6.2 RAG: answers grounded in project knowledge

RAG (retrieval-augmented generation) lets PIOS look up relevant project information before it answers a question or drafts content.

- Approved project documents and specifications are split into small passages and indexed.
- Each passage keeps its project, source document, file version and paragraph or line reference.
- Searches stay inside one project, so one project never reads another project's content.
- Every result shows where it came from. A passage without a source is not presented as grounded knowledge.
- RAG supplies context to agents. It does not approve requirements or mark tests as passed.

### 6.3 Status of MCP and RAG

Both are planned for Stage 3. Today the repository only reserves their service folders and contracts, and neither service runs.

---

## 7. Current architecture

```text
Browser (http://localhost:5173)
   │  React and TypeScript web app
   ▼
Gateway (127.0.0.1:8000)
   │  Health check and forwarding of every request
   ▼
Core service (127.0.0.1:8001)
   ├── SQLite database            runtime_data/pios.db
   ├── Project files              runtime_data/projects/<project-id>/
   ├── Windows Credential Manager Saved website logins
   ├── Playwright with Chromium   Exploration, flows, recording, automated tests
   └── Ollama (optional)          Local AI model
```

Example of running a flow:

1. The tester clicks Run.
2. The core checks that the flow is approved, the website is allowed and not production, and no other run is active.
3. A separate Playwright process opens the website and performs the approved steps.
4. A request guard blocks other websites and any save that is not a marked test record.
5. The report, log and screenshots are saved, and the Dashboard, Findings and Release update.

---

## 8. Technology and database

### 8.1 Technology stack

| Layer | Technology |
|---|---|
| Web app | React 18, TypeScript 5.7, Vite 6, Tailwind CSS 3, lucide-react icons |
| API | Python 3.11 or later, FastAPI 0.115, Uvicorn 0.34, Pydantic 2.11 |
| Data access | SQLAlchemy 2.0, Alembic 1.16 for migrations |
| Database | SQLite |
| Documents | python-docx for Word, openpyxl for Excel |
| Browser automation | Playwright 1.66 with Chromium, run through Node.js |
| Accessibility checks | axe-core |
| AI | Built-in rule-based provider; optional Ollama with a local model (default `qwen2.5:1.5b`) |
| Secrets | Windows Credential Manager through keyring |
| Testing | pytest, TypeScript compiler, Playwright |
| Startup | PowerShell scripts and Windows batch files |
| Source control | Git repository on GitHub |

### 8.2 Database tables

| Table | Holds |
|---|---|
| `organizations`, `users` | The single local identity |
| `projects` | Project name, profile and status |
| `environments` | Test websites, allowlist and test-data settings |
| `project_settings` | Saved analysis, test profile and other project settings |
| `source_registry` | Uploaded documents and their versions |
| `requirements`, `business_rules` | Requirements and rules with approval status |
| `test_cases` | Test cases, steps and approval status |
| `executions` | Test run results |
| `evidence_items` | References to evidence files (permanent) |
| `audit_events` | History of actions (permanent) |
| `agent_runs` | Each agent run (permanent) |
| `agent_findings` | Agent suggestions waiting for or after review |
| `finding_decisions` | Decisions made in the Findings inbox |
| `uat_rounds` | Imported UAT rounds and their results |

### 8.3 Files outside the database

Each project folder holds uploaded documents, screenshots, logs, automation drafts, Explorer results, flow plans and run reports, and saved browser sign-ins. Backups and service logs sit beside these folders in `runtime_data`.

---

## 9. Current safety controls and limitations

### 9.1 Safety controls (Built)

- Production environments cannot be allowed or run.
- Browser runs block other websites and unapproved saves.
- Flows run only after approval of their exact content.
- Passwords are kept out of the database and API responses.
- Audit, evidence and agent run records cannot be edited or deleted.
- Services listen only on the local computer.

### 9.2 Limitations

- One user and no access control.
- Windows-specific setup and secret storage.
- SQLite and loose JSON files are not suited to many people working at once.
- Long test runs hold a web request open, and run locks live in the memory of one process.
- Recording a flow and capturing an OTP or SSO sign-in open a browser window on the same computer.
- Explorer and flow results can be inaccurate and need human review.
- UAT results are not part of the quality score or release readiness, and findings are decided one at a time.
- No PDF reports and no direct Jira integration.

---

## 10. Hosting PIOS for multiple users (Proposed)

### 10.1 Target architecture

```text
Company users (browser)
   │  HTTPS
   ▼
Reverse proxy (Nginx or Caddy)
   ├── Web app (static build)
   └── API service (FastAPI)  ◄── Company sign-in (SSO)
          ├── PostgreSQL
          ├── File or object storage
          ├── Secrets vault
          └── Job queue
                 ├── Test runner workers (Playwright in containers) ──► QA and UAT websites
                 ├── Agent workers
                 └── Scheduler
          └── Self-hosted AI model (optional)
```

### 10.2 Hosting options

| Option | Setup | Best for |
|---|---|---|
| Company server or VM (recommended first) | Docker Compose on one Linux server inside the company network | A pilot or small team that wants data kept in-house |
| Private cloud | Managed containers, managed PostgreSQL, object storage and a managed vault on Azure or AWS | A growing team that wants less server maintenance |
| Public internet with SSO | Either of the above behind a secure gateway | Remote users without a VPN; needs the strongest security review |

### 10.3 Suggested server size for a pilot

These are starting estimates for about 10 to 25 users and should be confirmed with a load test.

| Component | Starting size |
|---|---|
| Application and database server | 8 CPU cores, 16 to 32 GB RAM |
| Storage | 200 GB SSD or more, plus separate backup storage |
| Test runners | 2 to 4 parallel browsers, about 1 to 2 GB RAM each |
| AI model (optional) | A GPU with 16 GB or more of memory, or a separate AI server |

---

## 11. Changes needed in detail

### 11.1 Sign-in and user accounts

- Add a sign-in page and session handling.
- Prefer company SSO through OpenID Connect, such as Microsoft Entra ID or Google Workspace. If SSO is not available, use email and password with strong hashing and multi-factor authentication.
- Use secure, HTTP-only cookies and protect against cross-site request forgery.
- Add user invitations, deactivation, session timeout and sign-out everywhere.
- Add new tables for users, sessions and memberships.

### 11.2 Roles and permissions

| Role | Can do |
|---|---|
| System admin | Manage users, system settings, backups and all projects |
| Project owner or QA lead | Manage a project, its members, test websites and approvals |
| Tester | Upload documents, draft and run tests, record results |
| Developer | View defects and evidence, comment and mark fixes ready for retest |
| Product owner | View results, answer questions and review improvements |
| Viewer | Read dashboards and reports |

- Check permission on every API endpoint, and deny access by default.
- Add project membership so users see only their assigned projects.
- Filter the project list, dashboards, search, screenshots and downloads by membership.
- Record the signed-in user on every approval, decision, run and audit event.
- Optionally require a second person to approve flows that save data.

### 11.3 Database

- Move from SQLite to PostgreSQL and add the PostgreSQL driver.
- Rewrite the SQLite-only triggers that protect permanent records, and review the migration and startup code.
- Move flow plans, run records, schedules and hidden-run lists from JSON files into tables.
- Store JSON settings in a queryable format where filtering is needed.
- Add indexes for project, status and date queries.
- Add version numbers to editable records so one user cannot silently overwrite another's change.
- Write a one-time migration that copies existing SQLite data and checks the counts.

### 11.4 File storage

- Replace absolute Windows paths with relative storage keys.
- Add a storage layer that works with a server disk for the pilot and S3-compatible or Azure Blob storage later.
- Serve screenshots and reports only after a permission check.
- Stream large uploads to disk. UAT imports currently read up to 400 MB into memory.
- Scan uploads for malware and set storage quotas and retention rules.

### 11.5 Secrets

- Replace Windows Credential Manager with a vault such as HashiCorp Vault, Azure Key Vault or AWS Secrets Manager.
- Encrypt saved browser sign-ins and limit who can use them.
- Pass secrets to a test runner only for the run that needs them.
- Rotate keys and record access to secrets.

### 11.6 Test runs and background jobs

- Turn exploration, flow runs, automated tests and agent runs into queued jobs with status, progress and cancel.
- Use a queue such as Redis with a worker framework, or a PostgreSQL-backed queue for a smaller setup.
- Run Playwright in isolated containers with limited CPU, memory and network access.
- Move run locks into the database so they work across several processes.
- Run the scheduler as its own process so scheduled runs happen once.
- Limit how many jobs each user and project can run.

### 11.7 Features that depend on the local computer

| Current feature | Needed change |
|---|---|
| Recording a flow in a visible browser | A remote browser streamed in the web page, or a small desktop helper |
| Saving an OTP or SSO sign-in | The same remote browser or desktop helper, with encrypted storage |
| Repository folder path | A Git URL with read-only access, or remove the field |
| SQLite path on an environment | Remove it, or replace it with an approved read-only connection |
| CLI bridge for older AI suggestions | Remove or disable it |
| Windows startup scripts | Docker images and a deployment pipeline |
| Localhost addresses in the web app and CORS | One HTTPS address with the API on the same site |

### 11.8 Security hardening

- Use HTTPS everywhere and add standard security headers.
- Keep the core service, database, queue and vault on a private network.
- Block test websites that point to internal or cloud metadata addresses unless an admin approves them.
- Run generated or edited Playwright scripts only inside the isolated runner.
- Add rate limits, upload limits and request size limits.
- Keep dependencies updated and scan them automatically.
- Carry out a security review and penetration test before wider use.

### 11.9 Team features

- Assign findings and test cases to people.
- Add comments and mentions on findings.
- Track a defect from open to fixed to retested.
- Decide several findings at once.
- Send email or Teams notifications for assignments and finished runs.
- Add user and project administration screens.
- Give each screen its own web address so links can be shared.

### 11.10 Operations

- Separate development, staging and production environments for PIOS itself.
- Automate builds, tests and deployments.
- Run database migrations as a controlled deployment step.
- Take daily backups of the database and files, keep copies off the server and test restores.
- Collect logs, metrics and uptime alerts.
- Document how to update, restore and respond to incidents.

### 11.11 AI in the hosted version

- Keep the rule-based provider as the default.
- Offer a self-hosted model inside the company network if better drafting is wanted.
- Queue AI requests and limit their use per user.
- Keep the rule that client documents are not sent to public AI services unless the company approves a change.
- When RAG is added, store its search index in PostgreSQL with the pgvector extension and apply the same project access rules to every search.
- When MCP is added, check each tool call against the signed-in user's role and project membership.

---

## 12. Rollout plan

| Phase | Scope | Outcome |
|---|---|---|
| 1. Prepare | Agree users, roles and hosting; stabilise the current app; split the large API module | A clear scope and a codebase ready for change |
| 2. Pilot | Sign-in, roles, project access, PostgreSQL, file storage, HTTPS, Docker, backups | The team can review UAT results, decide findings and download reports |
| 3. Automation | Secrets vault, job queue, isolated runners, scheduler | Tests and exploration run safely on the server |
| 4. Collaboration | Assignments, comments, defect tracking, notifications, remote browser | The whole QA and development team works in PIOS |
| 5. Go-live | Load testing, security review, penetration test, monitoring, training | Company-wide use |

### 12.1 Effort

The earlier product overview estimated 16 to 20 weeks at most for one developer to deliver hosting and multi-user support. A narrower pilot that leaves out browser automation would be a smaller first step. These figures are planning estimates and should be refined once the scope is agreed.

### 12.2 Moving existing data

1. Take and verify a full backup of the current data.
2. Migrate the database to PostgreSQL and the files to the new storage.
3. Re-enter saved website logins into the vault.
4. Assign existing projects to their owners.
5. Compare counts and spot-check reports and screenshots before switching over.

---

## 13. Decisions needed

1. How many people will use PIOS, and in which roles?
2. Will it run on a company server or in a private cloud?
3. Will users reach it only through the company network or VPN, or from the internet?
4. Which sign-in method should be used?
5. Should the pilot include browser automation, or start with review and reporting?
6. Is a self-hosted AI model needed at the start?
7. Who will operate the server, backups and updates?
8. How long should evidence and reports be kept?

---

## 14. Risks

| Risk | How to reduce it |
|---|---|
| Exposure of client documents or credentials | Private hosting, vault storage, access checks and a security review |
| A user reaching another project's data | Central permission checks and automated access tests |
| Test runners being misused | Isolated runners, approved targets and audit logs |
| Inaccurate automated findings | Human review and continued tuning of the Explorer and flow runner |
| Data loss | Off-server backups and regular restore tests |
| Scope growing too large | Deliver the pilot first and add features in phases |

---

## 15. Related documents

- `docs/HANDOVER.md`: detailed current behaviour, data model and API
- `docs/PIOS_PRODUCT_OVERVIEW.md`: earlier product overview
- `docs/TESTING_GUIDE.md`: step-by-step use of PIOS
- `docs/SCENARIO_PLANS.md`: end-to-end flow format and runner
- `docs/BACKUP_AND_RESTORE.md`: backup and restore
- `docs/architecture/`: architecture notes and decisions
