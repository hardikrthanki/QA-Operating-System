import type { ReactNode } from 'react'
import { ArrowRight, CheckCircle2, Sparkles } from 'lucide-react'
import { globalNext, localNext, stepProgress } from '../lib/progress'
import type { ProjectSummary } from '../lib/types'
import type { Screen } from './Shell'

export function NextStep({ summary, screen, busy, onNavigate, onRunQa, children }: {
  summary: ProjectSummary | null
  screen: Screen
  busy?: boolean
  onNavigate: (screen: Screen) => void
  onRunQa?: () => void
  /** Extra one-click actions for this screen, shown next to the main button. */
  children?: ReactNode
}) {
  if (!summary) return null
  const local = screen === 'start' ? null : localNext(summary, screen)
  const next = globalNext(summary)
  const progress = stepProgress(summary, screen)
  const showRunQa = Boolean(onRunQa) && (summary.qa?.approved_without_cases ?? 0) > 0
  const nextIsHere = next.screen === screen && !next.runQa

  const eyebrow = local ? 'On this screen' : screen === 'start' ? 'Do this next' : screen === 'setup' ? 'Your next task' : 'This step is done · next step'
  const title = local ? local.title : next.title
  const detail = local ? local.detail : next.detail

  return <section className={`next-step ${local || screen === 'start' ? 'is-local' : 'is-next'}`} aria-label="What to do next">
    <div className="next-step-copy">
      <span className="next-step-eyebrow">{!local && screen !== 'start' && screen !== 'setup' && <CheckCircle2 size={13} />}{eyebrow}</span>
      <h3>{title}</h3>
      <p>{detail}</p>
      {progress && <div className="next-step-progress" title={`${progress.done} of ${progress.total} ${progress.label}`}>
        <div className="next-step-track"><span style={{ width: `${Math.round((progress.done / progress.total) * 100)}%` }} /></div>
        <small>{progress.done} of {progress.total} {progress.label}</small>
      </div>}
    </div>
    <div className="next-step-actions">
      {children}
      {!local && next.runQa && onRunQa
        ? <button className="primary-btn" disabled={busy} title="Write draft test cases for approved requirements. They wait for your review." onClick={onRunQa}><Sparkles size={14} />Run QA</button>
        : !local && !nextIsHere && <button className="primary-btn" onClick={() => onNavigate(next.screen)}>{next.action}<ArrowRight size={14} /></button>}
      {local && showRunQa && <button className="secondary-btn" disabled={busy} title="Write draft test cases for requirements you already approved. They wait for your review." onClick={onRunQa}><Sparkles size={14} />Write test cases for {summary.qa?.approved_without_cases} approved</button>}
    </div>
  </section>
}
