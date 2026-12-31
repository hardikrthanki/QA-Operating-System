import { useEffect, useRef, useState } from 'react'
import { HelpCircle, X } from 'lucide-react'
import type { Screen } from './Shell'
import type { TestingPath } from '../lib/types'
import { PATH_LABEL, UAT_LABEL, nextStepAfter, requestUatGuide, stepsForScreen, troubleshootingFor, usesUatSteps } from '../lib/testingGuide'

type GuideEntry = {
  about: string
  action: string
  outcome: string
}

const SCREEN_GUIDES: Record<Screen, GuideEntry> = {
  flows: {
    about: 'Describe a task in plain language; PIOS proposes steps and checks, you review them, then it runs on an allowlisted QA/UAT website.',
    action: 'New flow: describe the task and what "done correctly" means, review the steps, confirm what to verify, then approve and run. Turn on "Also review usability" to see extra effort the run shows.',
    outcome: 'A report with the business checks (expected vs actual), the user journey, and usability findings — observed evidence kept separate from suggestions.',
  },
  start: {
    about: 'Your home view for the active project: where it stands, the one thing to do next, release readiness, and recent activity.',
    action: 'Pick a project with the switcher at the top left, then use the button in the "Do this next" bar.',
    outcome: 'Opens the screen where that next task is done.',
  },
  dashboard: {
    about: 'A side-by-side view of every project in PIOS, with pass rates and open items.',
    action: 'Click a project row to see its details below, then choose Open project to switch to it.',
    outcome: 'Open project makes that project active and opens its Overview.',
  },
  review: {
    about: 'Where you upload your product document and review the questions, gaps, and risks found in it.',
    action: 'Upload a file, resolve open findings, then mark the document review complete.',
    outcome: 'Extracted requirements are ready to approve on the Requirements tab.',
  },
  requirements: {
    about: 'Every rule pulled from your document, waiting for a human Approve or Reject decision.',
    action: 'Approve the rules that should be tested and reject headings, duplicates, or out-of-scope lines.',
    outcome: 'Approved requirements unlock draft test cases on the Test design tab.',
  },
  scenarios: {
    about: 'Draft test cases written for your approved requirements.',
    action: 'Review the drafts and click Approve on the ones you want to run (or Run QA to draft missing ones).',
    outcome: 'Approved test cases move to Run Tests so you can execute them.',
  },
  cases: {
    about: 'Your approved test cases ready to execute by hand, in Run mode, or with an approved Playwright script.',
    action: 'Pick a test case (or open Run mode) and record Passed, Failed, Blocked, or Skipped. Live QA runs can also return Not verified when a check has no defined expected result.',
    outcome: 'Saves the result and evidence, and updates Dashboard, Release readiness, and Reports.',
  },
  release: {
    about: 'The Go / No-Go readiness check based on approved requirements, approved tests, and recorded runs.',
    action: 'Read "What readiness is based on". Each missing check has a button that opens the screen where it is fixed.',
    outcome: 'When every check is met the verdict turns to Go. Not verified runs never count as passed.',
  },
  explore: {
    about: 'The Explorer walks your test website read-only and maps its screens, lists, filters and buttons. Anything odd it sees becomes a finding.',
    action: 'Choose the website and how to sign in, then Start exploring. Confirm or dismiss its findings, and create starter flows from the screen map.',
    outcome: 'A screen map that End-to-End Flows use for real names, draft starter flows to review, and confirmed findings that can later become defects.',
  },
  uattest: {
    about: 'Run a full acceptance testing round inside PIOS, across modules and roles.',
    action: 'Follow the Next line. Prepare: build a test plan, map the website and set what each role may do. Checks: create the checks, approve them and run them. Roles and the test website are under Setup. Review the results that need you, then publish the round.',
    outcome: 'A reviewed UAT round in UAT Results, findings to decide, and validation and developer action reports.',
  },
  uat: {
    about: 'Results from UAT Testing rounds and imported UAT files: every check, its outcome and screenshots, plus workflow coverage.',
    action: 'Open a round published from UAT Testing, or import a UAT results file. Filter the checks by module, result, priority or role. Click a check to see its steps and screenshots.',
    outcome: 'Bugs, improvements, observations and questions appear in Findings for you to decide. The quality score and Release readiness stay unchanged.',
  },
  findings: {
    about: 'One list of what was found: failed flow steps, usability findings, confirmed Explorer findings, failed test runs and UAT findings.',
    action: 'For each finding pick a severity and decide: Defect, Improvement, Question, or Not an issue (with the reason). PIOS highlights its suggestion; you decide.',
    outcome: 'Decided findings are kept with their evidence, even after a newer run, and feed the reports for developers, the product owner and the client.',
  },
  agents: {
    about: 'Local QA specialists that propose requirements, test cases, Playwright scripts, defects, and reviews.',
    action: 'Run an agent, then review its pending suggestions and click Approve or Reject.',
    outcome: 'Agents never auto-approve — only items you approve become part of the project.',
  },
  evidence: {
    about: 'The permanent audit trail of every approval, test run, screenshot, and agent action.',
    action: 'Filter by kind (documents, decisions, runs, agents). Screenshots and logs for a run are on that test case in Run Tests.',
    outcome: 'Gives you traceable proof of what was tested, when, and by whom.',
  },
  reports: {
    about: 'Downloadable summaries of your test cases, results, and coverage.',
    action: 'Download the Excel workbook, or open the Release or All projects report.',
    outcome: 'Downloads a local Excel file, or opens the report screen, from your current project data.',
  },
  setup: {
    about: 'Project settings, test website URLs, allowlist rules, and saved test logins.',
    action: 'Add a test website URL and allowlist QA/Staging, or store test credentials in Windows Credential Manager.',
    outcome: 'Lets Run Tests and Playwright run safely against test websites while Production stays blocked.',
  },
  observability: {
    about: 'Planned space for post-release monitoring, alerts, and regression trends.',
    action: 'No action needed yet — this stage is planned for a later phase.',
    outcome: 'Will connect live monitoring signals back into PIOS once enabled.',
  },
  knowledge: {
    about: 'Planned space for searchable project memory across past specs, defects, and runs.',
    action: 'No action needed yet — this stage is planned for a later phase.',
    outcome: 'Will let local agents reuse past project knowledge without leaving your machine.',
  },
  workflow: {
    about: 'The full start-to-end path: which screen to open, what to do there, and what each step unlocks.',
    action: 'Pick a step and press Open to go to its screen.',
    outcome: 'Each completed step unlocks the next one and the activity that depends on it.',
  },
  vision: {
    about: 'Overview of how PIOS works locally and what each stage covers.',
    action: 'Read through the stages or return to the Dashboard.',
    outcome: 'Helps you see how Requirements, Run Tests, and Release fit together.',
  },
}

export function ScreenGuide({ screen, path, onNavigate }: { screen: Screen; path: TestingPath; onNavigate: (screen: Screen) => void }) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const guide = SCREEN_GUIDES[screen]
  const here = stepsForScreen(path, screen)
  const next = nextStepAfter(path, screen)
  const trouble = troubleshootingFor(screen)

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false) }
    const onClick = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('mousedown', onClick)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('mousedown', onClick)
    }
  }, [open])

  useEffect(() => { setOpen(false) }, [screen])

  if (!guide) return null

  return <div className="screen-guide" ref={wrapRef}>
    <button
      type="button"
      className="guide-btn"
      aria-expanded={open}
      aria-label="How this screen works"
      onClick={() => setOpen(current => !current)}
    >
      <HelpCircle size={14} />
      <span>Guide</span>
    </button>
    {open && <div className="guide-popover" role="dialog" aria-label="Screen guide">
      <div className="guide-popover-head">
        <strong>How this screen works</strong>
        <button type="button" className="icon-btn" aria-label="Close guide" onClick={() => setOpen(false)}><X size={14} /></button>
      </div>
      <p className="guide-path">{usesUatSteps(screen) ? UAT_LABEL : PATH_LABEL[path]}</p>
      {here.length > 0 && <div className="guide-steps">
        <h4>Your steps on this screen</h4>
        {here.map(({ step, number, total }) => here.length > 4
          ? <details key={step.id} className="guide-step guide-step-fold">
            <summary><b>Step {number} of {total}: {step.title}</b></summary>
            <ul>{step.do.map(item => <li key={item}>{item}</li>)}</ul>
            <small><span>Done when:</span> {step.doneWhen}</small>
          </details>
          : <div key={step.id} className="guide-step">
            <b>Step {number} of {total}: {step.title}</b>
            <ul>{step.do.map(item => <li key={item}>{item}</li>)}</ul>
            <small><span>Done when:</span> {step.doneWhen}</small>
          </div>)}
      </div>}
      <dl className="guide-list">
        <div><dt>What this is</dt><dd>{guide.about}</dd></div>
        <div><dt>What to do</dt><dd>{guide.action}</dd></div>
        <div><dt>What happens next</dt><dd>{guide.outcome}</dd></div>
      </dl>
      {trouble.length > 0 && <div className="guide-trouble">
        <h4>If something looks wrong</h4>
        {trouble.map(item => <p key={item.problem}><b>{item.problem}.</b> {item.fix}</p>)}
      </div>}
      <div className="guide-actions">
        {next && <button type="button" className="primary-btn" onClick={() => { setOpen(false); onNavigate(next.screen) }}>Next: {next.title}</button>}
        <button type="button" className="secondary-btn" onClick={() => { setOpen(false); if (usesUatSteps(screen)) requestUatGuide(); onNavigate('workflow') }}>Open full testing guide</button>
      </div>
    </div>}
  </div>
}
