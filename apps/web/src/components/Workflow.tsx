import { useEffect, useState } from 'react'
import { ArrowRight, CheckCircle2, ListChecks, ShieldCheck, Sun } from 'lucide-react'
import type { Project, ProjectSummary, TestingPath } from '../lib/types'
import { cx, testingPath } from '../lib/ui'
import { DAILY_ROUTINE, GOLDEN_RULES, PATH_LABEL, PATH_STEPS, TROUBLESHOOTING, UAT_LABEL, UAT_STEPS, clearUatGuideRequest, uatGuideRequested } from '../lib/testingGuide'
import type { Screen } from './Shell'

const screenName: Partial<Record<Screen, string>> = {
  setup: 'Settings', review: 'Requirements → Document', requirements: 'Requirements → Requirements',
  scenarios: 'Requirements → Test design', cases: 'Run Tests', explore: 'Explore', flows: 'End-to-End Flows',
  findings: 'Findings', reports: 'Reports', release: 'Release', uattest: 'UAT Testing', uat: 'UAT Results',
}

type GuideTab = TestingPath | 'uat'

export function Workflow({ active, summary, onNavigate }: { active: Project | null; summary: ProjectSummary | null; onNavigate: (screen: Screen) => void }) {
  const projectPath = testingPath(active, summary)
  const [path, setPath] = useState<GuideTab>(() => uatGuideRequested() ? 'uat' : projectPath)

  useEffect(() => { setPath(current => current === 'uat' ? current : projectPath) }, [projectPath, active?.id])
  useEffect(() => () => clearUatGuideRequest(), [])

  const steps = path === 'uat' ? UAT_STEPS : PATH_STEPS[path]
  const label = path === 'uat' ? UAT_LABEL : PATH_LABEL[path]

  return <div className="wf-page">
    <div className="page-heading">
      <div>
        <h2>Testing guide</h2>
        <p>Follow the steps in order. Each step says where to go, what to do, and when it is done. Your project is on the <b>{PATH_LABEL[projectPath]}</b> path{active ? ` (${active.name})` : ''}.</p>
      </div>
    </div>

    <div className="wf-path-tabs" role="tablist" aria-label="Testing path">
      {(['existing_app', 'document'] as TestingPath[]).map(id => <button key={id} type="button" role="tab" aria-selected={path === id}
        className={cx('wf-path-tab', path === id && 'active')} onClick={() => setPath(id)}>
        {PATH_LABEL[id]}{id === projectPath && <span className="count-chip">your project</span>}
      </button>)}
      <button type="button" role="tab" aria-selected={path === 'uat'}
        className={cx('wf-path-tab', path === 'uat' && 'active')} onClick={() => setPath('uat')}>{UAT_LABEL}</button>
    </div>

    {path === 'uat' && <p className="muted">Use UAT Testing for a full acceptance round across modules and roles. It works on both project paths. PIOS reads your document, maps the website and drafts the checks. You approve them before they run.</p>}

    <ol className="wf-timeline" aria-label={`${label} steps`}>
      {steps.map((step, index) => <li key={step.id}>
        <div className="wf-marker" aria-hidden="true">{index + 1}</div>
        <article className="wf-card">
          <header className="wf-head">
            <div>
              <span className="wf-kicker">Step {index + 1} of {steps.length} · {step.id}</span>
              <h3>{step.title}</h3>
            </div>
            <button type="button" className="primary-btn wf-open" onClick={() => onNavigate(step.screen)}>Open {screenName[step.screen] ?? step.where}<ArrowRight size={14} /></button>
          </header>
          <div className="wf-grid">
            <section>
              <h4>What to do</h4>
              <ul className="wf-actions">{step.do.map(item => <li key={item}>{item}</li>)}</ul>
            </section>
            <section>
              <h4><CheckCircle2 size={13} />Done when</h4>
              <p className="wf-dependent">{step.doneWhen}</p>
            </section>
          </div>
          {index < steps.length - 1 && <div className="wf-next">Next → Step {index + 2}: {steps[index + 1].title}</div>}
        </article>
      </li>)}
    </ol>

    <section className="wf-card wf-section">
      <h3><ListChecks size={16} /> If something looks wrong</h3>
      <div className="wf-trouble">
        {TROUBLESHOOTING.map(item => <div key={item.problem} className="wf-trouble-row">
          <b>{item.problem}</b>
          <span>{item.meaning}</span>
          <span><b>Fix:</b> {item.fix}</span>
        </div>)}
      </div>
    </section>

    <div className="wf-two-col">
      <section className="wf-card wf-section">
        <h3><ShieldCheck size={16} /> Golden rules</h3>
        <ul className="wf-actions">{GOLDEN_RULES.map(rule => <li key={rule}>{rule}</li>)}</ul>
      </section>
      <section className="wf-card wf-section">
        <h3><Sun size={16} /> Daily routine (5 minutes)</h3>
        <ol className="wf-actions">{DAILY_ROUTINE.map(item => <li key={item}>{item}</li>)}</ol>
      </section>
    </div>
  </div>
}
