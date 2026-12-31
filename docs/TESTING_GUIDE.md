# PIOS Testing Guide: one clear flow, step by step

Written 25 Dec 2026. This is the order to follow for every project. Each step says **where to go**, **what to click**, **what you get**, and **when the step is done**. If you are unsure what to do next, open the **Dashboard**: the path card there ticks off these same steps from real data and has one button for the next open step.

---

## 0. Which path is my project?

PIOS asks this when you create a project: **"Do you have a product document for this app?"**

| Your situation | Choose | Path |
|---|---|---|
| You have a spec, PRD, BRD, user stories or a requirements sheet | **Yes, I have a document** | **Path B: Document project** |
| The app already exists (UAT/QA) and there is no usable document | **No, test the app as it is** | **Path A: Existing app** |

You can switch later from the Dashboard. Nothing is lost when you switch. If you get a document halfway through an existing-app project, upload it and you continue on Path B, keeping all your flows and results.

---

## Golden rules (apply to both paths)

1. **Never use Production.** PIOS blocks it, but only add QA, UAT, Staging, Dev or Local websites.
2. **Only test accounts and test data.** Any record PIOS creates must start with `QA-TEST`.
3. **A person approves everything.** PIOS only suggests; nothing counts until you approve it.
4. **"Not verified" and "Note" are never "Passed".** Look at them before you report.
5. **Re-check failures by hand before you report a bug.** Automated checks can be wrong (wrong button name, wrong expectation). A bug goes in the report only after you have seen it yourself.

---

## One-time setup (both paths)

| # | Where | What to do | Done when |
|---|---|---|---|
| S1 | **Dashboard** → **+ New project** | Enter the name, answer the document question, click **Create project**. | The project is selected at the top. |
| S2 | **Settings** → **Your test websites** → **Add your test website** | Enter the QA/UAT address, pick which system it is, and pick how you sign in: *OTP/SSO (sign in once in a browser window)*, *username and password* (stored in Windows Credential Manager), or *no sign-in*. | The website card says "Signed in" or "Tests sign in with a saved login". |
| S3 | **Settings** → **Advanced settings** → **All environments** | Tick **May create QA-TEST records** only if this website is a test system where PIOS may save `QA-TEST` records. Leave it off for read-only testing. | The setting matches what you are allowed to do. |
| S4 | **Settings** → project profile (optional) | For apps with demo sign-in buttons, set the test profile (demo sign-in button text, API address, known error texts). | Explorer and flows can sign in. |

If a website card later says **Sign-in expired**, click **Sign in again** before running anything.

---

## Path A: Existing app (no document)

**Short version:** Set up → Explore → Confirm explorer findings → Create flows → Approve flows → Run flows → Re-check failures → Decide findings → Reports → Release → Re-run after each release.

| # | Step | Where to go | What to click / do | What you get | Done when |
|---|---|---|---|---|---|
| A1 | **Set up the website** | Settings | One-time setup S1–S4 above | A website PIOS can open | Website is signed in |
| A2 | **Explore the app** | **Explore** | Choose the website and sign-in (saved sign-in, saved login, or demo account), set the start path (for example `/`), click **Start exploring**. Under *More options* you can raise max screens (up to 60) and minutes (up to 8). Click **Continue** to explore more screens. | A **screen map** (screens, buttons, fields, list columns) and a **Word report** of read-only checks per screen | Every screen you care about appears in *What PIOS knows* |
| A3 | **Confirm explorer findings** | **Explore** → *Findings to confirm* | For each finding look at the screenshot, then click **Confirm** (real) or **Dismiss** (not real). | Confirmed findings move to the Findings inbox | Nothing left to confirm |
| A4 | **Create flows** | **Explore** → *Starter flows* → **Create draft**, or **End-to-End Flows** → **New flow** | Use a starter flow per module, or describe one business task in plain words ("Create a QA-TEST zone, then rename it, then check it appears in the list"), plus *Done correctly means*. Other ways: *Record it in a browser*, or *From a test case*. | A draft flow with steps and checks | Draft created |
| A5 | **Review and approve flows** | **End-to-End Flows** → open the draft | Go through the wizard: *Review steps* → *Verify outcomes* (every check must have an expected value) → *Safety & run*. Then click **Approve only** or **Approve and run**. | An approved flow (it cannot change without a new approval) | All planned flows approved |
| A6 | **Run the flows** | **End-to-End Flows** → *Saved flows* | Click **Run** on a flow, or tick several in *Run several users in order* (for example Admin, then HR, then Accountant). | A run report per flow: per screen checks, screenshots, safety summary, usability notes | Every approved flow has a latest result |
| A7 | **Read and re-check results** | **End-to-End Flows** → **Results** → open a run | Read the headline. For each **Failed** check, look at the screenshot and repeat the step by hand. If the app was right and the flow was wrong (renamed button, wrong text), fix the flow (a repair creates a new draft to approve). If **Requests PIOS blocked** appears, mark each as **Only reads data** or **Not needed**. | A clear list of real problems | Every failure is either a real bug or a fixed flow |
| A8 | **Decide findings** | **Findings** | For each item click **Defect**, **Improvement**, **Question** or **Not an issue** (needs a reason). Set the severity. | Sorted, decided findings | *To decide* tab is empty |
| A9 | **Share reports** | **Reports** | Preview, then download **Defect report** (developers, Word/CSV/Copy for Jira), **Improvement report** (product owner), **Questions for the client**, **Test summary**. | Files ready to send | Sent to the right people |
| A10 | **Release decision** | **Release** | Read the verdict (*Ready – flows only*, *Not ready: flow failures*, *Not verified*). A person decides Go / No-Go. | A release decision | Decision recorded |
| ↻ | **Regression after each release** | **End-to-End Flows** → *Re-run automatically* | Pick read-only approved flows, the website and every N hours, or click **Run** after each new build. | *Since the last run* comparison | Runs again on each build |

---

## Path B: Document project

**Short version:** Set up → Upload document → Review document → Approve requirements → Approve test cases → Explore → Run tests (by hand and as flows) → Re-check failures → Decide findings → Reports → Release.

| # | Step | Where to go | What to click / do | What you get | Done when |
|---|---|---|---|---|---|
| B1 | **Set up the website** | Settings | One-time setup S1–S4 | A website PIOS can open | Website is signed in |
| B2 | **Upload the document** | **Requirements** → **Document** tab | First document: choose the file, click **Import and analyze**. Later documents: click **Upload document** in the page header and choose **New separate document** (another module or spec) or **New version of an existing document** (a revised spec, PIOS shows what changed). DOCX, XLSX/XLSM, CSV, TXT or MD, up to 20 MB. | Document analysis: understanding, business rules, dependencies, risks, open questions, gaps, assumptions | The file is listed |
| B3 | **Review the document** | **Document** tab, review steps 1–7 | Read each tab. Resolve or note questions and gaps; send open questions to the client (Reports → *Questions for the client*). Use **Add to requirements** for findings that must be tested. Click **Mark complete** at the end. | Settled questions and gaps | Review marked complete |
| B4 | **Approve requirements** | **Requirements** tab | Use **Approve N clear ones** and **Reject N headings**, then go through the rest. Only approved requirements get test cases. | Approved requirements | *Pending review* is 0 |
| B5 | **Approve test cases** | **Test design** tab | PIOS writes draft test cases for approved requirements (**Run QA** or **Write missing test cases** if any are missing). Approve the useful ones, reject the rest. | Approved test cases in Run Tests | No drafts pending |
| B6 | **Explore the app** (recommended) | **Explore** | Same as A2 and A3. | Screen map, so flows use the app's real button and field names | Map exists |
| B7 | **Run tests by hand** | **Run Tests** | Open **Run mode** and record each test: **P** Passed, **F** Failed (note required), **B** Blocked (note required), **S** Skipped. | Results with notes and evidence | Every approved test has a result |
| B8 | **Run tests as flows** (optional, for repeatable ones) | **End-to-End Flows** → **New flow** → *From a test case* | Make a flow from an approved test case, approve it, run it. Each run also records a result on that test case. | Automated, repeatable results | Key test cases automated |
| B9 | **Re-check and decide findings** | **End-to-End Flows** → Results, then **Findings** | Same as A7 and A8. | Decided findings | *To decide* is empty |
| B10 | **Reports and release** | **Reports**, **Release** | Same as A9 and A10. Release here also uses requirement coverage. | Reports and decision | Decision recorded |
| ↻ | **When the document changes** | **Document** → **Upload document** → *New version* | PIOS compares the versions; unchanged requirements keep their approvals and tests; you decide each changed or removed one. | Updated requirements and tests | All changes decided |

---

## Path C: UAT Testing round

Added 30 Dec 2026. Use this for a full acceptance round across modules and roles. It works on both Path A and Path B. In PIOS, open **Testing guide** and choose **UAT Testing round**.

**Short version:** Set up → Create a round and roles → Build the test plan → Map the website → Add and approve checks → Run → Review → Publish → UAT Results → Findings.

| # | Step | Where to go | What to click / do | What you get | Done when |
|---|---|---|---|---|---|
| C1 | **Set up the website and logins** | Settings | One-time setup S1–S4. Save a login for each role that signs in with a username and password. | A website and logins PIOS can use | The website is allowed and every role can sign in |
| C2 | **Create a round and its roles** | **UAT Testing** | **New round** → name → **Create round**. Click **Setup**. On **Roles and files** add each role, choose how it signs in, **Save roles**, and add files for upload steps. On **Round settings** choose the test website and scope. | A round with its roles | The round shows its test website and every role is saved |
| C3 | **Build the test plan from your document** | **UAT Testing** → **Prepare** → **Test plan** | Choose a project document and **Create test plan**, or **Upload a document**. Match document roles to login roles and **Confirm roles**. Accept, reject or edit items in *What to test*, *Business rules*, *Dependencies* and *Gaps and questions*. | A reviewed list of what to test, rules, dependencies and open questions | No plan items left to review |
| C4 | **Map the website for each role** | **UAT Testing** → **Prepare** → **Site map** | Tick roles and click **Map the website** (read-only). Open screens to see actions, fields and tabs; use **Compare roles**. Back on **Test plan**, check the matching screen for each item. | A screen map per role and screen matches for the plan | Each role has a map and plan items point to the right screens |
| C5 | **Create and approve checks** | **UAT Testing** → **Prepare** → **Role access**, then **Checks** | On **Role access** set what each role may do and **Save rules**. On **Checks** click **Add checks** → **Create checks for me**, choose the kinds and depth, **Preview**, then **Create drafts**. Do the items under *Left for you* by hand with **Add checks** → **Write my own**, **Copy from a flow or test case** or **Import a file**. Filter by *Needs your input* and complete those checks. Approve drafts one module at a time or all together; checks that save data need confirmation. | Approved checks | Every check to run is approved |
| C6 | **Run the round** | **UAT Testing** | **Run N approved checks**. **Pause**, **Stop** and **Resume** are available. | Results, logs and screenshots | Every approved check has finished |
| C7 | **Review the results** | **UAT Testing** → **Results** → **Review** | Choose a result, set priority for problems, fill in *What happened* and *Suggested action*, **Save and next**. **Rerun failed and blocked** after a fix. Open **Coverage** to see what is still untested. | Reviewed results | *Need review* is 0 |
| C8 | **Publish and download reports** | **UAT Testing** → **Publish** | **Publish**. Download the **Validation report** and **Developer action report**. | A published round and Word reports | Published and shared |
| C9 | **Read UAT Results** | **UAT Results** | Filter by module, result, priority or role; see workflow coverage and compare rounds. | The overall picture of the round | You know what passed and what is open |
| C10 | **Decide findings** | **Findings** | Decide each failure or improvement as in A8. | Decided findings | *To decide* is empty |
| ↻ | **Retest after a new build** | **UAT Testing** | **More** → **Copy for retest**, then **Map again** on **Site map** and read *Changed since the last map*. Create checks again for new screens, run the round, then **Compare with another round**. | What changed between rounds | New round reviewed |

The test plan and site map are planning aids. PIOS does not yet turn plan items into checks by itself; checks are added on the **Checks** tab.

---

## What to do when…

| Situation | What it means | What to do |
|---|---|---|
| A step says **Blocked: the saved sign-in has expired** | The website session ended | Settings → website card → **Sign in again**, then run again |
| A check is **Not verified** | PIOS saw the screen but had no expected value, or a request was blocked | Give the check an expected value in the flow, or classify the blocked request in the run report |
| A flow fails on "No button named …" | The button name in the flow does not match the screen | Fix the flow wording (repair) and approve the new draft. This is not an app bug. |
| A run says **Every write targets a QA-TEST record: failed** | The app tried to save something without `QA-TEST` in it, and PIOS stopped it | Make the record name use `{{record_name}}`, or test that step by hand |
| The Explorer reports "nothing happened" on an empty form | The save button may simply be disabled until required fields are filled | Check by hand; only report it if no message explains what is missing |
| Different roles see different screens | Role-based access | Make one flow per role (for example Admin, HR, Accountant) and run them in order |
| A UAT check cannot be approved | It has an open question, a missing role or no expected result | Read the message under the check, set up the role or edit the check, then approve again |
| **Publish** is disabled in UAT Testing | Some finished checks still need a result, or the round is running | Finish the **Review** tab so *Need review* is 0 |
| A plan item matches the wrong screen | Matching is based on wording | Open the item on **Test plan** and choose **Use this screen**, **Set screen** or **No screen** |
| You do not know what to do next | | Open the **Dashboard** and click the button on the path card |

---

## Daily routine (5 minutes)

1. Dashboard: read the path card and the **End-to-End Flows** and **Exploratory Testing & Findings** lanes.
2. Anything red: open it, re-check by hand, decide it in **Findings**.
3. New build? Run the flows (or let the schedule do it) and compare with the last run.
4. UAT round in progress? Open **UAT Testing** and clear the checks that need review.
5. End of the day: download the reports that changed and share them.
