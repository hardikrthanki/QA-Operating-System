# Plan: two project paths, hand-over, reporting and a simpler UI

Status: **Planned (not built)** unless a line says *Built*. Written 24 Dec 2026 at the person's request. Each phase starts only after approval.

## 1. Two kinds of project

PIOS asks one question when a project is created: **"Do you have a product document for this app?"**

| | **Existing app** (no document) | **Document project** |
|---|---|---|
| Typical case | Older projects, apps already live in UAT | New and upcoming projects |
| What PIOS learns from | The app itself (Explorer) | The document, then the app |
| Main test form | End-to-end flows | Approved test cases (manual or as flows) |
| Release is based on | Latest flow results | Requirement coverage + test results + flows |

The answer can change later: uploading a document turns an existing-app project into a document project and keeps every flow and result.

*Built (Phase 1, 24 Dec):* the type is asked at creation (`profile.testing_path`), the sidebar follows it, the Dashboard path card covers both paths and can switch them, and Release counts flows. Older projects follow whether a document is uploaded.

## 2. Steps for each path

### Path A — Existing app: Explore → Flows

| # | Step | Who | What PIOS produces | Done when |
|---|---|---|---|---|
| 1 | **Set up the website** — QA/UAT address, sign in once (OTP/SSO), mark sandbox if test records may be saved | QA | Website ready, saved sign-in | Website allowed and signed in |
| 2 | **Explore** — read-only walk through the app | PIOS, QA reviews | Screen map (screens, buttons, fields, list columns) + exploratory findings marked *Suggested* | Map exists; findings confirmed or dismissed |
| 3 | **Design flows** — one flow per business task, in plain words; PIOS proposes starter flows per module from the map *(planned)* | QA | Draft flows with steps and checks | Flows approved |
| 4 | **Run** — usability review on; classify blocked requests once | PIOS | Run reports with screenshots | Every approved flow has a result |
| 5 | **Triage findings** — failed checks, confirmed exploratory findings, usability findings | QA | Defects / improvements / questions | Inbox empty |
| 6 | **Report and release** | QA → audiences | Reports (section 4), verdict *Ready – flows only* | Shared |
| ↻ | **Regression** — schedule read-only flows after each release | PIOS | Comparison with last run | — |

### Path B — Document project: Document → Requirements → Tests → Run

| # | Step | Who | What PIOS produces | Done when |
|---|---|---|---|---|
| 1 | **Set up** project and website | QA | — | Website ready |
| 2 | **Upload document** — PIOS reads it | PIOS | Questions, gaps, risks | Questions answered (PO/client) |
| 3 | **Requirements** — approve or reject | QA / PO | Approved requirements | None pending |
| 4 | **Test design** — draft test cases | PIOS, QA approves | Approved test cases | None pending |
| 5 | **Explore** (recommended) — so flows use the real names | PIOS | Screen map | Map exists |
| 6 | **Run** — manual (Run Tests) and automated (flows from test cases; results link back to the test case) | QA / PIOS | Executions with evidence | Every approved case run |
| 7 | **Triage findings** — same inbox as Path A | QA | Defects / improvements / questions | Inbox empty |
| 8 | **Report and release** — coverage, results, risks | QA → audiences | Reports, Go / No-Go | Shared |

## 3. How knowledge is handed over

**Between agents** — one project knowledge store; every agent reads from it and writes only *suggestions*; a person's approval promotes them.

| Producer | Writes | Read by |
|---|---|---|
| Explorer | Screen map, exploratory findings | Flow designer, Test designer, Defect agent |
| Document reader | Requirements, questions, gaps, risks | Test designer, Release |
| Test designer | Test cases | Run Tests, Flow builder |
| Flow runner | Run reports, failed checks, usability findings | Defect agent, Release, Reports |
| Person | Approvals, test profile (rules, allowed/ignored requests), decisions | Everyone |

*Built today:* screen map → flow wizard; test profile; approved test cases → flows; flow results → Dashboard/Release; audit log of every decision.

**Between people** (planned) — a **Project hand-over** page and Word export: what the app is, which path, what is covered, how to run it (website, sign-in, flows), open findings, where evidence is, last results. A new tester reads one page instead of old chats.

## 4. Sharing findings — reports per audience

A **Findings inbox** (planned) collects failed checks, confirmed exploratory findings and usability findings. Each is decided once: **Defect** (developer), **Improvement** (product owner), **Question** (client/PO), or **Not an issue** (with reason). Nothing reaches an audience until a person decides it.

| Report | Audience | Contents | Format |
|---|---|---|---|
| **Defect report** | Developers | Title, steps to reproduce (from the flow), expected vs actual, screenshot, environment, build/date, severity, run link | Word; *Copy for Jira* text; CSV for bulk import |
| **Improvement report** | Product owner | Usability findings (seen in run vs suggestion), evidence, proposed change, benefit | Word |
| **Questions for the client** | Client / PO | Open document questions and gaps, flow questions | Word, Excel |
| **Test summary / Release report** | Client, management | One page: verdict, modules tested, pass/fail counts, open defects by severity, top risks, what was not tested | Word (PDF later) |
| **Run report** | QA team | Full per-screen checks with evidence | In PIOS + Word |
| **Test cases workbook** | QA / client | Approved test cases | Excel *(Built)* |

The Reports page shows one card per report with its audience, **Preview** and **Download**, and only enables a report when there is data for it (with the reason when not).

## 5. Simpler navigation and UI

Sidebar after the change:

```
Dashboard                      (path card + status)
── Work (follows the project's path)
   Existing app:  Explore · Flows
   Document:      Document & Requirements · Test design · Run Tests · Flows · Explore
── Results
   Findings  ·  Release  ·  Reports
── Settings  ·  Help
```

Changes:
- **Remove** from the sidebar: *Projects* (becomes the project switcher at the top), *How to work* (moves into Help/Guide), the *Coming soon* group (moves to Help → Roadmap).
- **Move** Explorer out of *QA Agents* into its own **Explore** step. *QA Agents* and *Evidence & History* move under Settings → Advanced / Reports → History.
- **Remove** the four engine buttons on the Dashboard (they repeat the sidebar).
- Every screen: one primary button, other actions in a *More* menu, advanced options in collapsed sections, empty states that say the next step.
- Show steps that do not apply to the project's path only when asked ("Show all tools").

## 6. Phases (each needs approval)

1. **Paths and navigation** — *Built 24 Dec:* project type at creation; path-aware sidebar (Work / Results / Settings); path card for both paths with switching; removed Projects, How to work and Coming soon from the sidebar and the Dashboard engine cards. *Not yet:* the "More" menu pattern on every screen.
2. **Explore as a step** — *Built 24 Dec:* Explore is its own screen (run the Explorer with limits under More options, confirm or dismiss exploratory findings, starter flows, the screen map) and is in the sidebar for both paths; QA Agents moved under "+ More tools". Starter flows: one read-only draft per module from the screen map (`GET …/scenario-plans/starters`), opened in the flow wizard for review. *Not verified in the browser with real explored data* (API test only).
3. **Findings inbox** — *Built 24 Dec:* Findings screen under Results; sources: failed/blocked steps and usability findings from the latest run of each approved flow, Explorer findings a person confirmed, failed/blocked test runs not made by a flow. Each is decided once (Defect / Improvement / Question / Not an issue with a reason), with severity; PIOS only highlights a suggestion. Decisions are stored with a copy of the finding (`finding_decisions`, migration `0005`), can be reopened, and are audited. The Dashboard path card gained "Decide the findings" on both paths. *Not yet:* Release readiness does not count open defects; sharing is Phase 4.
4. **Reports** — *Built 24 Dec:* Defect (developers), Improvement (product owner), Questions for the client (decided questions plus open document questions and gaps) and Test summary (counts, no verdict). Word for all four; CSV for the three item reports (defect CSV in Jira's import columns); Copy for Jira per defect; each card shows its reason when there is no data yet. Plain PIOS layout (decided). PDF later. *Not verified:* Word and CSV downloads were tested through the API only, not clicked in the browser.
5. **Project hand-over** — *Built 24 Dec:* Hand-over screen under Results (`GET …/handover`) and Word export (`GET …/handover/word`, audited). Shows about/path, how to run (environments, approved flows, schedule), coverage, last results, open findings and decided defects, and where evidence is, with no secrets. *Not verified:* Word download button was tested through the API only, not clicked in the browser.

## 7. Decisions

Made 24 Dec: ask the project type at creation (switchable later) · reports in Word now, PDF later · defects as Copy for Jira + CSV first · exploratory findings must be confirmed by a person before they can become defects · start with Phase 1.

Decided 24 Dec, for Phase 4: client reports use the plain PIOS layout, no company name or logo (the person said "plain"). Can be revisited later.
