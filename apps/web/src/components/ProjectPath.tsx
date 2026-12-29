import { ArrowRight, Check, Compass, FileText, Send, Sparkles } from 'lucide-react'
import type { FlowStatus, Project, ProjectSummary, TestingPath } from '../lib/types'
import { cx } from '../lib/ui'
import type { Screen } from './Shell'

type PathStep = { title: string; detail: string; done: boolean; screen: Screen; action: string }

function findingsStep(ran: boolean, open: number | null): PathStep {
  return { title: 'Decide the findings', detail: open ? `${open} to decide: defect, improvement, question or not an issue` : ran ? 'Nothing waiting' : 'Failures, usability findings and confirmed Explorer findings collect here.',
    done: ran && open === 0, screen: 'findings', action: 'Open Findings' }
}

function existingAppSteps(project: Project, exploredAt: string | null, screensKnown: number, flows: FlowStatus | null | undefined, findingsOpen: number | null): PathStep[] {
  const site = project.environments.find(env => env.is_allowlisted && !env.is_read_only && env.base_url)
  const approved = flows?.approved ?? 0
  return [
    { title: 'Add your test website', detail: site ? `${site.name} · ${site.base_url}` : 'QA or UAT address, and sign in once. Production is never used.',
      done: Boolean(site), screen: 'setup', action: 'Open Settings' },
    { title: 'Let the Explorer map the app', detail: exploredAt ? `${screensKnown} screen(s) known · explored ${new Date(exploredAt).toLocaleDateString()}` : 'Read-only walk through the screens. Flows then use the real button and field names.',
      done: Boolean(exploredAt), screen: 'explore', action: 'Open Explore' },
    { title: 'Describe and approve end-to-end flows', detail: approved ? `${approved} approved flow(s)` : exploredAt ? 'Start from the starter flows on Explore, or describe a task in plain words.' : 'One flow per business task, in plain words. You review the steps and checks.',
      done: approved > 0, screen: 'flows', action: 'Open End-to-End Flows' },
    { title: 'Run the flows', detail: approved ? `${flows?.passed ?? 0} of ${approved} passed in their latest run${flows?.not_run ? ` · ${flows.not_run} not run` : ''}` : 'Each flow’s latest result counts towards release readiness.',
      done: approved > 0 && !flows?.not_run, screen: 'flows', action: 'Open End-to-End Flows' },
    findingsStep(approved > 0 && approved > (flows?.not_run ?? 0), findingsOpen),
  ]
}

function documentSteps(project: Project, summary: ProjectSummary, exploredAt: string | null, findingsOpen: number | null): PathStep[] {
  const site = project.environments.find(env => env.is_allowlisted && !env.is_read_only && env.base_url)
  const req = summary.requirements
  const cases = summary.scenarios
  const exec = summary.execution
  const ran = exec.total - exec.not_run
  return [
    { title: 'Upload the product document', detail: summary.source_file || 'PIOS reads it on this computer and lists questions and gaps.',
      done: Boolean(summary.source_file), screen: 'review', action: 'Open Document' },
    { title: 'Decide the requirements', detail: req.total ? `${req.total - req.pending} of ${req.total} decided` : 'Approve or reject what PIOS found in the document.',
      done: req.total > 0 && req.pending === 0, screen: 'requirements', action: 'Open Requirements' },
    { title: 'Approve the test cases', detail: cases.total ? `${cases.approved} approved · ${cases.pending} to review` : 'PIOS drafts test cases for approved requirements.',
      done: cases.approved > 0 && cases.pending === 0, screen: 'scenarios', action: 'Open Test design' },
    { title: 'Add the website and explore it', detail: !site ? 'So test cases can also run as flows on the real screens.' : exploredAt ? `${site.name} · explored ${new Date(exploredAt).toLocaleDateString()}` : `${site.name} · not explored yet`,
      done: Boolean(site && exploredAt), screen: site ? 'explore' : 'setup', action: site ? 'Open Explore' : 'Open Settings' },
    { title: 'Run the tests', detail: exec.total ? `${ran} of ${exec.total} run · ${exec.passed} passed` : 'Manually in Run Tests, or as flows from test cases.',
      done: exec.total > 0 && exec.not_run === 0, screen: exec.total ? 'cases' : 'flows', action: exec.total ? 'Open Run Tests' : 'Open End-to-End Flows' },
    findingsStep(ran > 0, findingsOpen),
  ]
}

/** Dashboard guide: the steps of this project's testing path, ticked from real data, with one button for the next one. */
export function ProjectPath({ project, summary, path, exploredAt, screensKnown, flows, findingsOpen, busy, onNavigate, onRunQa, onSwitchPath }: {
  project: Project
  summary: ProjectSummary
  path: TestingPath
  exploredAt: string | null
  screensKnown: number
  flows?: FlowStatus | null
  findingsOpen: number | null
  busy?: boolean
  onNavigate: (screen: Screen) => void
  onRunQa?: () => void
  onSwitchPath: (path: TestingPath, then?: Screen) => void
}) {
  const steps = path === 'document' ? documentSteps(project, summary, exploredAt, findingsOpen) : existingAppSteps(project, exploredAt, screensKnown, flows, findingsOpen)
  const next = steps.find(step => !step.done)
  const failing = (flows?.failed ?? 0) + summary.execution.failed + summary.execution.blocked
  const doneTitle = failing ? `Fix or re-run ${failing} failing test(s) or flow(s)`
    : flows?.not_verified || summary.execution.not_verified ? 'Give the unverified checks a known expected result'
    : 'Everything passes · re-run after each release'
  const writeCases = path === 'document' && onRunQa && (summary.qa?.approved_without_cases ?? 0) > 0
  return <section className="nb-card project-path">
    <div className="project-path-main">
      <span className="next-step-eyebrow"><Sparkles size={13} />{path === 'document' ? 'Document project · document → requirements → tests' : 'Existing app · explore → flows'}</span>
      <h3>{next ? next.title : doneTitle}</h3>
      <ol className="project-path-steps">
        {steps.map((step, i) => <li key={step.title} className={cx(step.done && 'is-done', step === next && 'is-next')}>
          <span className="project-path-mark">{step.done ? <Check size={13} strokeWidth={3} /> : i + 1}</span>
          <span><b>{step.title}</b><small>{step.detail}</small></span>
        </li>)}
      </ol>
      <div className="next-step-actions">
        <button className="primary-btn project-path-go" onClick={() => onNavigate(next ? next.screen : 'release')}>
          <Send size={14} />{next ? next.action : 'Open Release'}<ArrowRight size={14} /></button>
        {writeCases && <button className="secondary-btn" disabled={busy} onClick={onRunQa}><Sparkles size={14} />Write test cases for {summary.qa?.approved_without_cases} approved</button>}
      </div>
    </div>
    {path === 'existing_app' ? <aside className="project-path-doc">
      <span className="project-path-doc-icon"><FileText size={20} /></span>
      <b>Got a product document?</b>
      <p>Switch to the document path: PIOS turns it into requirements and test cases, and Release also measures requirement coverage. Flows and results stay.</p>
      <button className="secondary-btn" disabled={busy} onClick={() => onSwitchPath('document', 'review')}>Use a document<ArrowRight size={14} /></button>
    </aside> : <aside className="project-path-doc">
      <span className="project-path-doc-icon"><Compass size={20} /></span>
      <b>No document after all?</b>
      <p>Test the app as it is: explore it, then describe end-to-end flows. Requirements and test cases you already have stay.</p>
      <button className="secondary-btn" disabled={busy} onClick={() => onSwitchPath('existing_app')}>Switch to Explore → Flows<ArrowRight size={14} /></button>
    </aside>}
  </section>
}
