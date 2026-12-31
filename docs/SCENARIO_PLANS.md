# Scenario plans

A scenario plan turns a business flow, written in plain language or as step lines, into structured steps, data checks and expected results that a person reviews, approves and then runs against an allowlisted QA or UAT website.

Status: **UI + API.** Available in the sidebar under **End-to-End Flows** (`apps/web/src/components/EndToEndFlows.tsx`). Supports single-user flows, multi-user sequential suites (`POST …/run-suite`), and cross-user `{{record_name}}` handoffs (must start with `QA-TEST`). See HANDOVER §10 for all routes.

## Current behaviour

**Screen.** End-to-End Flows has three tabs: **New flow**, **Saved flows** and **Results**. New flow is a four-stage wizard:

1. **Describe** — a banner with what PIOS already knows (screens found by Explorer, approved test cases), test website, saved sign-in, then one of three starts:
   - *Describe it*: the task in plain words plus "Done correctly means". "Create test draft" calls `POST …/draft` with `outcome`, `title` and `login_role`.
   - *From a test case*: pick an approved test case (`POST …/from-test-case/{case_id}`). No typing; the flow stays linked to the case.
   - *Record it*: a browser window opens on the test website, the person does the task once, and PIOS writes the steps (`POST …/record`, polled with `GET …/record/{id}`).
   Then a flow name and *Also review usability*.
2. **Review steps** — step cards in plain words, the modules each step touches and whether it saves data. Questions PIOS could not answer are listed under "PIOS needs your answer"; "Check these" lists grounding notes; a fold-out lists every name PIOS matched to the app. *Edit steps* opens the plan as step lines (`PUT …/text`); an approved plan can be copied into a new draft.
3. **Verify outcomes** — checks grouped as Screen, Saved data, Cross-module and Calculation, each marked Ready or "Needs expected value". *Add a check* adds screen text, an API field check, a before/after change, or a calculation against a profile rule (a new rule can be entered here; it is merged into the test profile).
4. **Safety & run** — environment, sign-in, "Record each run as an execution of" (link to an approved test case, `PUT …/link`), data changes, sandbox status, the QA-TEST record name, a confirmation for data changes, and a list of what still blocks the run. Buttons: *Approve only*, *Approve and run* (or *Run flow*), *Stop*.

Saved flows lists every plan with its latest result and a one-click **Run**, runs several in order as a suite, and has **Re-run automatically** (below). Results lists the latest run of each flow by default (filter by result, show all runs) and opens the run report (below), which shows **What PIOS checked** one card per screen. Old runs and flows can be **hidden** (`hidden-runs.json`, a plan's `hidden` flag); nothing is deleted and they can be shown again. The latest result of each approved, visible flow counts on the project Dashboard and in Release readiness (see `docs/HANDOVER.md` §9).

## Using what PIOS already knows (less writing)

- **Project context** (`flow_context.py`, `GET …/scenario-plans/context`): the screen catalog is built from the newest Explorer results — each screen's path, name, module, buttons, tabs, table columns and form fields with their choices. Approved test cases, requirements and profile rules are listed alongside.
- **Grounded drafting** (no model): when the task is plain language, each phrase ("open orders", "choose Growth in portfolio", "click place order") is matched to a real screen, button, field or choice from the catalog. Exact names win, then a unique partial match, then close spelling. A name that matches nothing or more than one thing becomes a question, never a guess. A field with choices gets a select step; a click on save/submit/place/delete-like buttons marks the step as saving data, and a question is added if no QA-TEST value is marked. Quoted text in "Done correctly means" becomes an `Expect`; without it the step gets a question. The local model is used only when nothing matched; if the model is down, the grounded draft is still returned when there is one.
- **Starter flows** (`starter_flows()`, `GET …/scenario-plans/starters`, shown on the Explore screen): one read-only draft per module from the screen catalog, no model. Each screen opens and expects its heading; a list is counted; up to two filters get their first real choice and the Search/Apply button; `Expect every row <column> contains <choice>` only where a column has the filter's name; a Reset/Clear button gets a recount compared with the first count. Sign-in, logout, password and OTP routes are skipped. The text goes through `parse-text`, so it is a normal draft the person reviews and approves.
- **From a test case**: an approved case with a Live QA plan is converted directly; otherwise its steps are grounded as above. 409 for a case that is not approved.
- **Recording** (`recorder.py`, `safe_recorder.cjs`): see HANDOVER §13 for safety. Clicks, typed values and choices become step lines; a link click that opens another screen becomes an `Open` step; repeated typing in one field keeps the last value; a typed value containing QA-TEST becomes `{{record_name}}`; secret-like fields are skipped with a note. The result is a draft that still needs "done correctly" checks and approval.
- **Execution history**: a flow linked to a test case writes an `executions` row per run (result, log and last screenshot as evidence, `db_check_result = flow_run:<run id>`, audit `test_case.flow_run`), so it counts on Run Tests, the Dashboard and Release.
- **Likely fix when the app changes**: when a run fails because a named button or field is missing, the runner lists what the screen did show, and PIOS proposes the closest name (`repairs` in the report). *Use "<name>"* creates a new draft (`POST …/repair`); the approved flow is never edited.
- **Since the last run**: each run is compared with the previous run of the same flow — result change, checks whose result changed, new checks, time change, and whether the flow was edited in between.
- **Re-run automatically** (`GET/PUT …/schedule`, stored in `flow-schedule.json`): approved flows that never save data re-run every N hours (1–168) on one environment while PIOS is running; the report's `trigger` is `schedule`. Flows that save data are refused. A run is skipped (with the reason in `last_error`) when another live run is active.

1. **Create.** Four ways, all saved as `draft`:
   - **Quick paste** (`POST …/parse-text`): a deterministic line parser (syntax below). No model.
   - **Describe in plain language** (`POST …/draft`): if the text is already written as step lines it is parsed as above (`source = text_parser`). Otherwise it goes to the local model (Ollama, loopback only) with a fixed prompt, and the reply is cleaned (see *Trust limits*).
   - **Auto-generate from project** (`POST …/generate-from-project`): from approved test cases that already have Live QA plans (at most 10).
   - **Form builder** (`POST …/scenario-plans`): a hand-written plan.
2. **Review.** `GET …/scenario-plans/{id}` returns the plan with its `fingerprint` (SHA-256 over everything a reviewer sees, not including approval status), its `open_items`, and `text` (the plan as step lines) or, when the plan uses something step lines cannot express (bool inputs, test data, a custom record prefix, allowed write errors, other action types), `text: null` with the reason in `text_note`. `PUT` edits a draft; `PUT …/text` replaces a draft from step lines (422 on a parse error); an approved plan cannot be edited (409).
3. **Approve.** `POST …/approve` with the fingerprint the reviewer saw, and `confirm_data_changes: true` if any step writes data. Refused (409) when the fingerprint is stale, there are open questions, a step has no expected result (screen text or a data check), or the data changes are not confirmed.
4. **Run.** `POST …/run` (or `…/run-suite` for several flows in order) with an environment id. Refused (409) unless every plan is approved and unchanged; (403) for production, read-only or non-allowlisted environments; (403) when a plan saves data and the environment is not marked **May create QA-TEST records** (`allows_test_writes`); (404) for an unknown environment. A second live run in the same project returns 409 while the first is active.
5. **Report.** The run writes `scenario-plans/runs/<run-id>/report.json` (suite: `suite-report.json`) with the run id, plan id and fingerprint, environment, sign-in used, result (PASS / FAIL / BLOCKED / NOT_VERIFIED), how the run ended, the screenshot list, the full log, and **structured step results**: for each step its status, modules, expectation source and timing (`duration_ms`, `load_ms`, `wait_ms`, `opened_path`), and for each check its label, result, expected, actual, detail, the value a field held before it was filled (`previous`) and — for rule checks — the rule, formula, source and tolerance. When the run was started with `review_usability: true` the report also has a `usability` section (below).

   The report also has `safety`: the environment settings checked before the run, and what the request guard counted (save requests let through, blocked outside save steps, blocked for a missing QA-TEST marker, requests to other sites blocked, sign-in requests). The report never claims "no production data changed"; it states what was checked and counted.

   The screen leads with one takeaway: a headline card (result, business checks passed, one headline — likely fix, failed check, why the run was blocked, "N improvements found" with the top finding, or "Task passed" — and up to three next steps). Below it are a one-line evidence-based safety summary and "Since the last run", then collapsed sections: *Agent path* (route, the agent's actions, screens and run time, labelled as an automated agent's path, not a person's effort), *All findings* (confidence, impact, benefit, caution), *Business checks* (open when something failed or is not verified), *What this review can and cannot show*, and *Technical details* (every check, screenshots, log).

## Usability review (optional lens)

Turned on per run (`review_usability`; on by default in the wizard, the Saved flows **Run** button, the schedule and the API — send `false` to skip it). Built by `services/core/app/usability.py` from the run's own step results; it never changes the business result.

- **Observed** findings come only from this run's evidence: a field had to be entered again although it already held a different value; the flow went back to a screen it had already left; opening a screen landed somewhere else; a screen took 3 s or more to be ready; a named control was not found; the app returned errors. Each lists the steps, the evidence and a suggested improvement, kept in separate columns.
- **Suggestions** are ideas the run did not prove (for example a direct link to the saved result). They are labelled as suggestions, with low confidence and a caution.
- Fields that look like confirmation or safety input (confirm, verify, re-enter, repeat, password, PIN, OTP) are never reported as repeated entry, and PIOS never suggests removing a confirmation or safety step to reduce clicks. The aim is successful, safe completion, not the fewest clicks.
- Summary: actions, screens, page changes, total time, time spent waiting, steps not run, and counts of observed findings and suggestions.
- Wording: titles say what the run showed, not how a person felt — "Potential friction: "Portfolio" entered twice", "Potential friction: the path returns to /orders", "Opening /positions showed /login instead", "Slow screen: …", "Not found by name: …".
- **Limits:** one run on a test system, so timings are indicative. Counts are the automated agent's actions and run time; they do not show whether a real person would find a step confusing. Confusing labels and whether the user knows what to do next are not measured; PIOS reports only what the recorded steps show.

Execution reuses `live_runner.run_live_plan` and `safe_live_runner.cjs`, the same runner as Live QA. Run isolation rules are in HANDOVER §13.

## Step-line syntax (Quick paste)

| Line | Meaning |
|---|---|
| `Title: …` · `Role: ADMIN` · `Demo: <account>` | Flow title; sign in with a saved login or a demo account |
| `Open /path` or `Open /path as Name` | Start a step on that screen |
| `Writes: <what it saves>` | This step may save data; the text is listed as a data change to confirm |
| `Module: Orders, Positions` | Modules this step touches (comma or arrow separated) |
| `Question: …` | An open question; approval is blocked until it is removed or answered |
| `Click <button>` · `Fill <label> = <value>` · `Select <label> = <option>` · `Wait <ms>` | Screen actions (Wait is clamped to 100–10000 ms). For a field with no visible label or placeholder, `<label>` may be the field's `name` exactly as Explorer lists it (for example `Select zone_id = West`). |
| `Expect <text>` · `Forbid <text>` | Text that must / must not show |
| `Input <name> = <value>` | A known value for rule formulas |
| `Capture <name> after <label>` · `Capture <name> = <regex>` | Read a number from the screen |
| `API /path save a = field, b = field` | GET the path (same API origin, signed-in session) and remember fields |
| `API /path check <field> <op> [value]` | Check a field in the response |
| `Compare <name> <op> [value] [from <base>]` | Check a remembered value |
| `Expect every row <column> contains <value>` · `… is <value>` | Every row of the list on screen has the value in that column (`is` = the whole cell). The column may be a grouped header's bottom name or its full name. A missing column fails; an empty list is Not verified; when only one page of a longer list is shown, the check says so. Counts as the step's expected result. |
| `Count <name>` (or `Count rows as <name>`) | Remember the list size: the "of N entries" total when the list shows one, else the rows shown. Use with `Compare after unchanged from before` to check that a reset returns the original count. |
| `Continue` · `Continue as Name` | Start a new step on the screen already open |
| `Switch to <role>` | Change role for the next `Open` line (UAT Testing only) |
| `Click exactly <name>` · `Click #2 <name>` · `Fill #2 <label> = <value>` | Match the whole name, or use the nth match |
| `Optionally <action>` | Skip the action when it cannot be done |
| `Pick <label> = <option> [searching <text>]` | Choose from a standard, custom or searchable dropdown |
| `Row <text> [-> <button>]` | Open a table row or click a control in it |
| `Confirm <button>` | Click a button in a confirmation dialog; marks the step as writing data |
| `Upload <file> [with <button>]` | Upload a CSV, PDF, PNG, JPG, XLSX or TXT file from the upload folder |
| `Download <button> [named <text>]` | Check that a file downloads |
| `Key <key>` · `Reload` · `Screenshot [label]` | Press a key, reload the page, take an extra screenshot |
| `Remember page as <name>` · `Open ${name}` | Save the current page address and open it later. `${name}` also works in values and expected text. |
| `Expect refusal` | The server may refuse this step's save |
| `Expect message <text>` · `Expect menu A, B` | A toast or validation message; menu items |
| `Expect button <name>` · `Expect no button <name>` · `Expect disabled <name>` · `Expect enabled <name>` | Control availability. `Expect button exactly <name>` matches the whole name |
| `Clear <label>` · `Pick <label> = first option` · `Confirm Yes\|OK\|Confirm` | Empty a field; choose whatever is offered first; use the first of these buttons that is shown |
| `Must be saved` · `Must refuse <button>` · `Must save once with <button>` | The website accepted the save; clicking saves nothing; double-clicking makes one record. The last two click the button themselves |
| `Must show <value> [beside <label>]` · `Must list <record> with <value>` · `Must not list <record> with <value>` · `Must find no rows` | What the screen or the record's row shows |
| `Must sort by <column>` · `Must change page` | The list sorts; the next page shows other rows |
| `Must refuse access` | This role cannot open the page |
| `Must load in <n> seconds` · `Must fit a phone` · `Must have named controls` | Speed, phone width and names for screen readers |

**Automatic filter checks.** After every `Select`, PIOS waits for the list to reload and looks for a column named like the field (label, `name` without `_id`, aria label or placeholder). If one exists it checks every row contains the chosen option; if none does, it adds a neutral note with the entry count ("no Zone column to check the rows against"), which is never counted as Pass.

**Plain words.** In *Describe it*, "count the rows", "check every row's Location contains West" and "check the count returns to the original" (after an earlier count) become the lines above; a column the Explorer did not see on that screen is kept as written with a note.

**Blocked requests.** In read-only steps every same-site POST is blocked. When a blocked request may be a data load (for example a list loaded with `POST /get-installations`), the step gets a **Not verified** check listing it, and the report offers **Only reads data** (let it through on later runs and in Explorer) or **Not needed** (keep blocking, stop flagging). The choices are saved in the test profile and can be removed under Settings → Advanced settings → Requests PIOS lets through.

Operators: `equals` (`=`), `is not` (`!=`), `contains`, `is empty`, `is not empty`, `increased by N from <base>`, `unchanged from <base>`, `matches rule <rule>`. Fields use dotted paths (`items.0.quantity`). `{{record_name}}` may appear in values, expected text and API paths; it is replaced with the run's shared record name, which must start with `QA-TEST` and use only letters, digits, space, `_`, `.` and `-`. `{{record_code}}` is replaced with a short lowercase code made from the same name (`qt-` plus its last 10 digits, for example `qt-1225101530`; a hash when the name has fewer than 6 digits), for code fields that limit length or format. Add a suffix (`{{record_code}}-z`) when one run creates several records that need different codes.

`matches rule` uses a rule from the project's test profile (`PUT /projects/{id}/test-profile`): the expected value is computed by PIOS from the rule's formula and the values captured in the run, never taken from the app. A rule without a `source` gives **Not verified**, never Pass. A value missing at check time gives **Not verified**, never zero.

UAT Testing also replaces `{{run}}` (four letters or digits, new on every run), `{{run_digits}}` (nine digits), `{{today}}` or `{{today+7}}` (a date) and `{{spaces}}` (three spaces).

## Trust limits (what the model can and cannot do)

- The model can only propose expectations whose `source_ref` **and** `text` appear in the tester's description (whitespace and case are ignored). Anything else becomes a question, "Needs a value from you: …".
- Click, fill and select actions are kept only when the button, field and value are quoted in the description (or the value is `{{record_name}}`). Other actions become questions.
- The model cannot set inputs, login settings or the record prefix, and its output is never executed.
- A model draft is never run. It needs the same approval as a hand-written plan.
- If the text is not step lines and Ollama is unreachable, the draft endpoint returns 503 and nothing is saved.

## Safety boundary

- Same-origin only: all requests to other origins are blocked, reads included.
- Writes only inside an approved `writes_data` step in `full` mode; the write window closes after that step.
- **Record boundary:** inside the write window, a write is let through only if its body or URL carries the record prefix (`QA-TEST`), or its URL contains a record id the app returned for a marked write earlier in the same run. Anything else is aborted and fails the step ("Every write targets a QA-TEST record"). Approved sandbox hosts from the test profile are exempt. Sign-in requests are allowed only while signing in.
- **Sandbox flag:** writing plans need an environment marked `allows_test_writes` (Settings → "May create QA-TEST records"). It cannot be set on Prod or read-only environments. PIOS cannot check that the environment really is a test system; the flag records that a person said so.
- `Fill <label> = env:QA_OS_TEST_<NAME>` types a secret from an environment variable of the core. Other `env:` names are refused.
- UAT Testing extends the record boundary across a round and adds two opt-in allowances; see section 10.8 of `HANDOVER.md`.
- One live run per project at a time. Credentials come from Windows Credential Manager; nothing in a plan stores a password.

## Stop, timeout and partial completion

- **Stop:** the stop flag is checked between steps. Steps after the stop are not run and the log says so. If a step does not finish within the grace period, the process is ended and the result is BLOCKED ("the run was ended mid-step; check the data it was changing").
- **Timeout:** a run that exceeds the Live QA limit is ended and reported as BLOCKED.
- **Partial:** a stopped run reports what ran. Steps that did not run are not shown as passed.

## Verified

- `tests/test_scenario_plan.py`: approval, fingerprint and open-item rules; model output trust limits (quoted expectations and quoted actions only); parser-first drafting without the model; the step-line parser including data checks; `{{record_name}}` substitution in API paths and rejection of unsafe record names; multi-user suites; the sandbox flag (403 without it, 422 on Prod).
- **Controlled trading app** (`test_controlled_trading_app_*`): a local fixture with an order form (contract, strike, expiry, side, quantity, price, QA-TEST reference), `/api/orders`, `/api/positions` and a P&L screen. The flow places an order, checks every saved order field through the API, checks the position quantity increased by 50, captures Net P&L from the screen and compares it with an independent profile rule `(ltp - avg_price) * qty_after` (tolerance 0.01, with a cited source). The correct app passes (expected 275, actual 275); an app that doubles P&L fails on that rule check (expected 275, actual 550) while the order checks still pass.
- `tests/test_live_runner.py::test_write_step_only_lets_through_writes_that_target_a_test_record`: an unmarked write is blocked and fails the step; an update by the id of a record created in the run goes through; an update to another record is blocked.
- Off-site read blocking: `tests/test_live_runner.py::test_reads_to_other_sites_are_blocked_and_reported`.
- Step-line editing: plan to text and back keeps steps, checks, modules and questions; plans the text form cannot express are not offered as text; text edits are refused once approved; the draft endpoint keeps the chosen sign-in (`tests/test_scenario_plan.py`).
- Hiding and Dashboard link: `test_hidden_runs_and_flows_keep_evidence_and_flow_results_reach_the_dashboard` (usability default on; `last_run` on the plan list; `flows` on the project dashboard; hiding a run keeps its report readable; hiding a flow keeps it approved and removes it from the counts; malformed run ids are refused).
- Usability lens: `tests/test_usability.py` (repeated entry vs a kept value, confirmation fields skipped, backtracking, slow screens, redirects, missing controls, suggestions labelled as such) and `test_usability_review_separates_observed_friction_from_suggestions_on_a_controlled_app` (a real run where the portfolio must be chosen again on the order screen: one observed finding on steps 1–2, one suggestion, business checks still pass).
- The wizard and report screens were checked in the browser against that controlled-app run.
- Project knowledge (`tests/test_flow_context.py`): grounding unit tests (matches, ambiguous and unknown names become questions, writes without a QA-TEST value get a question), recorded-event conversion, repair proposals and run comparison. One end-to-end test on a local order app: real Explorer run, context endpoint, draft from an approved test case with the model unavailable, approve and run (PASS, Execution row written), button renamed in the app (FAIL with a repair proposal and "since last run"), repair draft approved and run (PASS), grounded draft from plain words, schedule refused for a writing flow, scheduled read-only run (PASS, trigger `schedule`). Starter flows: a unit test (placeholders skipped, row check only with a matching column, no non-filter buttons, sign-in route skipped, parses with no open questions and no writes) and, in the same end-to-end test, the starters endpoint after the real Explorer run, `parse-text` from a starter, then `exists` true. A real headless recording of an auto-acting page, and recording with saves refused (403) on a non-sandbox environment.
- The new wizard starts (knowledge banner, Describe / From a test case / Record tabs) and the schedule panel were checked in the browser on the Agri One project. Clicking *Use this*, *Start recording*, *Turn on* and the report's fix button were not clicked there, to avoid adding data to that project; they are covered by the tests above.

- Report safety summary: the order-app test asserts one save request let through (`POST /api/orders`) on a sandbox environment. The redesigned report was checked in the browser only on a blocked Agri One run (headline shows the block reason, no "Nothing to fix"); the "improvements found" and "likely fix" headlines were built and type-checked but not viewed with a real run.

## Not verified / not built

- **Execution history for unlinked flows.** Only flows linked to a test case write Execution rows. Other plan runs are report files only and do not count on Run Tests, the Dashboard or Release.
- **Grounding limits.** Matching is by words, not meaning: a task that names things differently from the app (synonyms, abbreviations) produces questions. The catalog only knows screens Explorer reached by links and seed paths; screens behind multi-step forms or dialogs are not in it.
- **Recording with a person.** Only headless recording was tested. A real headed recording on the QA website has not been done. Drag-and-drop, file uploads, hover menus and canvas widgets are not recorded.
- **Scheduler.** Runs only while the core process is running; no catch-up beyond one run when PIOS starts after a missed time. No notification is sent; results appear under Results and in the schedule status.
- **Real applications.** Only local fixture apps are tested, including the controlled trading app above. No run against OolTool or another real system has been performed.
- **Record boundary limits.** The boundary is a marker or same-run id in the request. An app that saves through a request carrying neither is blocked (safe, but the flow fails). An app whose request contains the marker yet also changes other records is not detected.
- **Rule editor.** A new rule can be added from the wizard's calculation check; there is no screen to list, edit or delete existing rules (use `PUT …/test-profile`).
- Impact-on-other-modules checks beyond the API and compare checks a tester writes.
- **List checks on a real site.** Verified on the LMM UAT site on 24 Dec (flow "Dashboard and Installations - filters and card totals", PASS): `Count` read "4 of 643 entries"; the Total, Delayed and Cancelled card numbers matched the list counts; `Expect every row Status contains Delayed` / `Cancelled` passed on 2 rows each; reset returned to 4. Filters on Zone, AO and Vendor change the count (4 → 3, 0, 0) but the list has no such column, so their rows are not checked (Note, never Pass). Expired-sign-in detection was seen on UAT (steps Blocked with "sign in again"). An earlier run read the list while the site's own spinner was showing and failed wrongly; the runner now waits for the filter's reload request, a spinner over the list, a greyed-out list, and two quiet checks in a row. The Explorer's read requests have not run on UAT. There is no runner test with a fixture DataTables list yet.
- **Dashboard card values against list totals.** Not automatic; write `Capture` on the card and `Count` on the list, then `Compare`.

## Next step

Run Explorer on the real QA environment, then create one read-only flow from an approved test case, run it, and record one flow by hand to see how much the grounding and recorder still ask.
