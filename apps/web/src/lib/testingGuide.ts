// Single source of truth for the step-by-step testing guide.
// Read by the per-screen Guide (ScreenGuide.tsx) and the Help page (Workflow.tsx).
// Keep in sync with docs/TESTING_GUIDE.md.
import type { Screen } from '../components/Shell'
import type { TestingPath } from './types'

export type GuideStep = {
  id: string
  title: string
  screen: Screen
  where: string
  do: string[]
  doneWhen: string
}

export const PATH_LABEL: Record<TestingPath, string> = {
  existing_app: 'Existing app (no document)',
  document: 'Document project',
}

export const PATH_STEPS: Record<TestingPath, GuideStep[]> = {
  existing_app: [
    {
      id: 'A1', title: 'Set up the website', screen: 'setup', where: 'Settings',
      do: ['Add your QA or UAT address and choose how to sign in (OTP/SSO once in a browser, username and password, or no sign-in).', 'Tick "May create QA-TEST records" only for a test system.'],
      doneWhen: 'The website card says "Signed in" or "Tests sign in with a saved login".',
    },
    {
      id: 'A2', title: 'Explore the app', screen: 'explore', where: 'Explore',
      do: ['Choose the website and sign-in, then click Start exploring.', 'Under More options raise max screens or minutes, and click Continue to go further.'],
      doneWhen: 'Every screen you care about appears under What PIOS knows.',
    },
    {
      id: 'A3', title: 'Confirm explorer findings', screen: 'explore', where: 'Explore',
      do: ['Open each finding and look at its screenshot.', 'Click Confirm if it is real, or Dismiss if it is not.'],
      doneWhen: 'No findings are left to confirm.',
    },
    {
      id: 'A4', title: 'Create flows', screen: 'flows', where: 'End-to-End Flows',
      do: ['Use a starter flow from Explore (Create draft), or click New flow.', 'Describe one business task in plain words and say what "done correctly" means.'],
      doneWhen: 'A draft flow exists for each task you want to test.',
    },
    {
      id: 'A5', title: 'Review and approve flows', screen: 'flows', where: 'End-to-End Flows',
      do: ['Go through Review steps, then Verify outcomes (every check needs an expected value).', 'Click Approve only, or Approve and run.'],
      doneWhen: 'Every planned flow is approved.',
    },
    {
      id: 'A6', title: 'Run the flows', screen: 'flows', where: 'End-to-End Flows',
      do: ['Click Run on a flow in Saved flows.', 'To test several roles in order, tick them under Run several users in order.'],
      doneWhen: 'Every approved flow has a latest result.',
    },
    {
      id: 'A7', title: 'Re-check failures by hand', screen: 'flows', where: 'End-to-End Flows (Results)',
      do: ['Open a run and read the headline and the failed checks.', 'Repeat the failing step by hand. If the flow was wrong, fix it; if the app was wrong, it is a bug.', 'For Requests PIOS blocked, choose Only reads data or Not needed.'],
      doneWhen: 'Every failure is either a real bug or a fixed flow.',
    },
    {
      id: 'A8', title: 'Decide findings', screen: 'findings', where: 'Findings',
      do: ['For each item choose Defect, Improvement, Question or Not an issue (a reason is required).', 'Set the severity.'],
      doneWhen: 'The To decide tab is empty.',
    },
    {
      id: 'A9', title: 'Share reports', screen: 'reports', where: 'Reports',
      do: ['Preview, then download the Defect report, Improvement report, Questions for the client or Test summary.'],
      doneWhen: 'The right files have gone to the right people.',
    },
    {
      id: 'A10', title: 'Release decision', screen: 'release', where: 'Release',
      do: ['Read the verdict and what it is based on.', 'A person decides Go or No-Go.'],
      doneWhen: 'The decision is recorded.',
    },
  ],
  document: [
    {
      id: 'B1', title: 'Set up the website', screen: 'setup', where: 'Settings',
      do: ['Add your QA or UAT address and choose how to sign in.', 'Tick "May create QA-TEST records" only for a test system.'],
      doneWhen: 'The website card says "Signed in" or "Tests sign in with a saved login".',
    },
    {
      id: 'B2', title: 'Upload the document', screen: 'review', where: 'Requirements → Document',
      do: ['Choose the file (DOCX, XLSX, CSV, TXT or MD) and click Import and analyze.', 'Later, click Upload document to add another document or a new version.'],
      doneWhen: 'The file is listed and its analysis is ready.',
    },
    {
      id: 'B3', title: 'Review the document', screen: 'review', where: 'Requirements → Document',
      do: ['Go through the review steps: understanding, rules, dependencies, risks, questions, gaps, assumptions.', 'Resolve or note open questions and gaps; use Add to requirements where something must be tested.', 'Click Mark complete.'],
      doneWhen: 'The review is marked complete.',
    },
    {
      id: 'B4', title: 'Approve requirements', screen: 'requirements', where: 'Requirements → Requirements',
      do: ['Use Approve N clear ones and Reject N headings.', 'Go through the rest and approve or reject each.'],
      doneWhen: 'Pending review is 0.',
    },
    {
      id: 'B5', title: 'Approve test cases', screen: 'scenarios', where: 'Requirements → Test design',
      do: ['Click Run QA, or Write missing test cases if any approved requirement has none.', 'Approve the useful test cases and reject the rest.'],
      doneWhen: 'No draft test cases are pending.',
    },
    {
      id: 'B6', title: 'Explore the app (recommended)', screen: 'explore', where: 'Explore',
      do: ['Run Explore as in the existing-app path, then confirm or dismiss its findings.'],
      doneWhen: 'The screen map exists, so flows use the real names.',
    },
    {
      id: 'B7', title: 'Run tests by hand', screen: 'cases', where: 'Run Tests',
      do: ['Open Run mode and press P (Passed), F (Failed), B (Blocked) or S (Skipped).', 'Failed and Blocked need a note.'],
      doneWhen: 'Every approved test case has a result.',
    },
    {
      id: 'B8', title: 'Automate key tests as flows (optional)', screen: 'flows', where: 'End-to-End Flows',
      do: ['Click New flow, then From a test case.', 'Approve the flow and run it. Each run also records a result on its test case.'],
      doneWhen: 'The key test cases have an approved flow.',
    },
    {
      id: 'B9', title: 'Re-check and decide findings', screen: 'findings', where: 'Findings',
      do: ['Re-check each failure by hand, then decide it as Defect, Improvement, Question or Not an issue.'],
      doneWhen: 'The To decide tab is empty.',
    },
    {
      id: 'B10', title: 'Reports and release', screen: 'reports', where: 'Reports and Release',
      do: ['Download the reports you need.', 'On Release, read the verdict and make the Go / No-Go decision.'],
      doneWhen: 'The decision is recorded and the reports are shared.',
    },
  ],
}

export type Trouble = { problem: string; meaning: string; fix: string; screens: Screen[] }

export const TROUBLESHOOTING: Trouble[] = [
  { problem: 'Blocked: the saved sign-in has expired', meaning: 'The website session ended.', fix: 'Setup → website card → Sign in again, then run again.', screens: ['setup', 'flows', 'explore'] },
  { problem: 'Not verified', meaning: 'The check has no expected value, or a request was blocked.', fix: 'Give the check an expected value, or classify the blocked request in the run report.', screens: ['flows', 'cases', 'explore'] },
  { problem: 'No button named …', meaning: 'The button name in the flow does not match the screen.', fix: 'Repair the flow wording and approve the new draft. This is not an app bug.', screens: ['flows'] },
  { problem: 'Every write targets a QA-TEST record: failed', meaning: 'The app tried to save a record without QA-TEST in its name, and PIOS stopped it.', fix: 'Use {{record_name}} in the record name, or test that step by hand.', screens: ['flows'] },
  { problem: 'Save button stays disabled on an empty form', meaning: 'Usually required fields are still empty.', fix: 'Check by hand. Report it only if no message explains what is missing.', screens: ['flows', 'explore'] },
  { problem: 'Different roles see different screens', meaning: 'Role-based access.', fix: 'Make one flow per role (for example Admin, HR, Accountant) and run them in order.', screens: ['flows'] },
  { problem: 'Finding looks wrong', meaning: 'Automated checks can be wrong.', fix: 'Re-check by hand before you report a bug. Dismiss it or mark it Not an issue with a reason.', screens: ['explore', 'findings'] },
]

export const GOLDEN_RULES = [
  'Never use Production. Only add QA, UAT, Staging, Dev or Local websites.',
  'Use only test accounts and test data. Any record PIOS creates must start with QA-TEST.',
  'A person approves everything. PIOS only suggests.',
  '"Not verified" and "Note" are never "Passed". Look at them before you report.',
  'Re-check a failure by hand before it goes into a bug report.',
]

export const DAILY_ROUTINE = [
  'Dashboard: read the path card and the two lanes (End-to-End Flows, Exploratory Testing & Findings).',
  'Anything red: open it, re-check by hand, decide it in Findings.',
  'New build: run the flows (or let the schedule run them) and compare with the last run.',
  'End of day: download the reports that changed and share them.',
]

/** Steps of the given path that are done on this screen, in order (with their position). */
export function stepsForScreen(path: TestingPath, screen: Screen): { step: GuideStep; number: number; total: number }[] {
  const steps = PATH_STEPS[path]
  return steps
    .map((step, index) => ({ step, number: index + 1, total: steps.length }))
    .filter(item => item.step.screen === screen)
}

/** The step after the last step done on this screen, or null when this screen is the end. */
export function nextStepAfter(path: TestingPath, screen: Screen): GuideStep | null {
  const steps = PATH_STEPS[path]
  let last = -1
  steps.forEach((step, index) => { if (step.screen === screen) last = index })
  if (last < 0) return null
  return steps[last + 1] ?? null
}

export function troubleshootingFor(screen: Screen): Trouble[] {
  return TROUBLESHOOTING.filter(item => item.screens.includes(screen)).slice(0, 2)
}
