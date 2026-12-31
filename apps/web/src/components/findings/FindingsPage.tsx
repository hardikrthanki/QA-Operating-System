import { useCallback, useEffect, useState } from 'react'
import { Bug, HelpCircle, Lightbulb, RotateCcw, XCircle } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { API, request } from '../../lib/api'
import type { Project } from '../../lib/types'
import { cx, severityLabel } from '../../lib/ui'
import type { Screen } from '../Shell'

type Decision = 'defect' | 'improvement' | 'question' | 'not_issue'
type Source = 'flow' | 'usability' | 'explore' | 'test_run' | 'uat'
const PAGE = 40
type Finding = {
  key: string; source: Source; title: string; detail: string; severity: string | null
  suggested: Decision | null; status: string | null; still_seen: boolean
  evidence: Record<string, unknown> & { steps_to_reproduce?: string[]; run_id?: string; screenshot?: string | null }
  decision: { decision: Decision; reason: string; severity: string | null; decided_at: string | null } | null
}
type Inbox = { items: Finding[]; counts: Record<'open' | Decision, number>; explore_to_confirm: number }
type Tab = 'open' | Decision

const DECISIONS: Array<{ id: Decision; label: string; plural: string; who: string; icon: LucideIcon }> = [
  { id: 'defect', label: 'Defect', plural: 'Defects', who: 'for developers', icon: Bug },
  { id: 'improvement', label: 'Improvement', plural: 'Improvements', who: 'for the product owner', icon: Lightbulb },
  { id: 'question', label: 'Question', plural: 'Questions', who: 'for the client or product owner', icon: HelpCircle },
  { id: 'not_issue', label: 'Not an issue', plural: 'Not an issue', who: 'with the reason', icon: XCircle },
]
const SOURCE_LABELS: Record<Source, string> = { flow: 'Flow run', usability: 'Usability', explore: 'Explorer', test_run: 'Test run', uat: 'UAT results' }
const SEVERITIES = ['critical', 'high', 'medium', 'low']

function screenshotUrl(projectId: string, item: Finding) {
  const { run_id: runId, screenshot } = item.evidence
  if (!runId || !screenshot) return null
  if (item.source === 'flow') return `${API}/projects/${projectId}/scenario-plans/runs/${runId}/screenshots/${screenshot}`
  if (item.source === 'explore') return `${API}/projects/${projectId}/explore/${runId}/files/${screenshot}`
  if (item.source === 'uat') return `${API}/projects/${projectId}/uat/${runId}/screenshots/${encodeURIComponent(screenshot)}`
  return null
}

export function FindingsPage({ active, notify, onNavigate }: {
  active: Project | null
  notify: (text: string, kind?: 'success' | 'error') => void
  onNavigate: (screen: Screen) => void
}) {
  const projectId = active?.id || ''
  const [inbox, setInbox] = useState<Inbox | null>(null)
  const [tab, setTab] = useState<Tab>('open')
  const [source, setSource] = useState<Source | 'all'>('all')
  const [saving, setSaving] = useState<string | null>(null)
  const [severity, setSeverity] = useState<Record<string, string>>({})
  const [reasonFor, setReasonFor] = useState<string | null>(null)
  const [reason, setReason] = useState('')

  const load = useCallback(async () => {
    if (!projectId) return
    try { setInbox(await request<Inbox>(`/projects/${projectId}/findings`)) }
    catch (error) { notify(error instanceof Error ? error.message : 'Could not load findings', 'error') }
  }, [projectId, notify])

  const [kind, setKind] = useState('')
  const [shown, setShown] = useState(PAGE)
  const [uatRound, setUatRound] = useState('')
  const [role, setRole] = useState('')

  useEffect(() => { void load() }, [load])
  useEffect(() => { setShown(PAGE) }, [tab, source, kind, uatRound, role, projectId])

  if (!active) return <div className="empty-state panel"><h3>Choose a project first</h3><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>

  async function decide(item: Finding, decision: Decision | 'open', why = '') {
    setSaving(item.key)
    try {
      await request(`/projects/${projectId}/findings/decision`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ key: item.key, decision, reason: why, severity: decision === 'open' ? null : severity[item.key] || item.severity || null }),
      })
      setReasonFor(null); setReason('')
      notify(decision === 'open' ? 'Finding reopened.' : `Marked as ${DECISIONS.find(d => d.id === decision)?.label.toLowerCase()}.`)
      await load()
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not save the decision', 'error')
    } finally { setSaving(null) }
  }

  const items = (inbox?.items || []).filter(item => (tab === 'open' ? !item.decision : item.decision?.decision === tab) && (source === 'all' || item.source === source) && (tab !== 'open' || !kind || item.suggested === kind)
    && (!uatRound || item.evidence.uat_round === uatRound) && (!role || item.evidence.role === role))
  const sources = Array.from(new Set((inbox?.items || []).map(item => item.source)))
  const uatItems = (inbox?.items || []).filter(item => item.source === 'uat')
  const uatRounds = Array.from(new Set(uatItems.map(item => item.evidence.uat_round).filter((name): name is string => typeof name === 'string' && Boolean(name))))
  const roles = Array.from(new Set(uatItems.filter(item => !uatRound || item.evidence.uat_round === uatRound).map(item => item.evidence.role).filter((name): name is string => typeof name === 'string' && Boolean(name)))).sort()

  return <div className="page-stack findings-page">
    <div className="page-heading"><div>
      <h2>Findings</h2>
      <p>Everything the runs, the Explorer and imported UAT results found, in one list. Decide each once: a defect for developers, an improvement for the product owner, a question for the client, or not an issue. Nothing is shared until you decide it.</p>
    </div></div>

    {inbox && inbox.explore_to_confirm > 0 && <div className="empty-box">
      <div><strong>{inbox.explore_to_confirm} Explorer finding(s) wait for you to confirm.</strong> Only confirmed ones come into this list.</div>
      <button className="secondary-btn" onClick={() => onNavigate('explore')}>Open Explore</button>
    </div>}

    <div className="findings-bar">
      <div className="findings-tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'open'} className={cx('flow-chip', tab === 'open' && 'active')} onClick={() => setTab('open')}>To decide <small>{inbox?.counts.open ?? 0}</small></button>
        {DECISIONS.map(item => <button key={item.id} role="tab" aria-selected={tab === item.id} className={cx('flow-chip', tab === item.id && 'active')} onClick={() => setTab(item.id)}>
          {item.plural} <small>{inbox?.counts[item.id] ?? 0}</small></button>)}
      </div>
      <div className="findings-tabs">
      {tab === 'open' && sources.includes('uat') && <label className="findings-source">Suggested
        <select value={kind} onChange={event => setKind(event.target.value)}>
          <option value="">All</option><option value="defect">Defects</option><option value="improvement">Improvements</option><option value="question">Questions and observations</option>
        </select></label>}
      {uatRounds.length > 1 && <label className="findings-source">UAT round
        <select value={uatRound} onChange={event => { setUatRound(event.target.value); setRole('') }}>
          <option value="">All</option>{uatRounds.map(name => <option key={name} value={name}>{name}</option>)}
        </select></label>}
      {(roles.length > 1 || role) && <label className="findings-source">Role
        <select value={role} onChange={event => setRole(event.target.value)}>
          <option value="">All roles</option>{roles.map(name => <option key={name} value={name}>{name}</option>)}
        </select></label>}
      {sources.length > 1 && <label className="findings-source">Source
        <select value={source} onChange={event => setSource(event.target.value as Source | 'all')}>
          <option value="all">All sources</option>
          {sources.map(name => <option key={name} value={name}>{SOURCE_LABELS[name]}</option>)}
        </select></label>}
      </div>
    </div>

    {!inbox ? <p className="muted">Loading findings…</p> : items.length === 0 ? <div className="empty-box">
      <div>{tab === 'open'
        ? inbox.items.length ? 'Nothing waiting for a decision.' : 'No findings yet. Failed flow steps, usability findings, confirmed Explorer findings, failed test runs and imported UAT findings land here.'
        : `No findings marked as ${DECISIONS.find(d => d.id === tab)?.label.toLowerCase()} yet.`}</div>
      {tab === 'open' && !inbox.items.length && <button className="secondary-btn" onClick={() => onNavigate('flows')}>Open End-to-End Flows</button>}
    </div> : <ul className="findings-list">
      {items.slice(0, shown).map(item => {
        const shot = screenshotUrl(projectId, item)
        const steps = item.evidence.steps_to_reproduce || []
        const shownSeverity = item.decision?.severity || item.severity
        return <li key={item.key} className="nb-card findings-item">
          <div className="findings-meta">
            <span className="flow-chip">{SOURCE_LABELS[item.source]}</span>
            {shownSeverity && <span className={`agent-sev sev-${shownSeverity}`}>{severityLabel(shownSeverity)}</span>}
            {item.status && <small className="muted">{item.status === 'suggestion' ? 'Suggestion, not seen in the run' : item.status.replace('_', ' ')}</small>}
            {!item.still_seen && <small className="muted">· not seen in the latest run</small>}
            {typeof item.evidence.flow === 'string' && <small className="muted">· {item.evidence.flow}</small>}
            {typeof item.evidence.case_ref === 'string' && <small className="muted">· {item.evidence.case_ref}</small>}
            {item.source === 'uat' && typeof item.evidence.role === 'string' && <small className="muted">· {item.evidence.role}</small>}
            {item.source === 'uat' && uatRounds.length > 1 && typeof item.evidence.uat_round === 'string' && <small className="muted">· {item.evidence.uat_round}</small>}
          </div>
          <b className="findings-title">{item.title}</b>
          {item.detail && <p className="findings-detail">{item.detail}</p>}
          {(steps.length > 0 || shot) && <details className="flow-more">
            <summary>Evidence <small className="muted">· {[steps.length ? `${steps.length} step(s)` : '', shot ? 'screenshot' : '', typeof item.evidence.environment === 'string' ? item.evidence.environment : ''].filter(Boolean).join(' · ')}</small></summary>
            {steps.length > 0 && <ol className="findings-steps">{steps.map((step, i) => <li key={i}>{step.replace(/^\d+\.\s*/, '')}</li>)}</ol>}
            {shot && <a href={shot} target="_blank" rel="noreferrer">Open screenshot</a>}
          </details>}

          {item.decision ? <div className="findings-decided">
            <span><b>{DECISIONS.find(d => d.id === item.decision?.decision)?.label}</b>
              {item.decision.reason && <> · {item.decision.reason}</>}
              {item.decision.decided_at && <small className="muted"> · {new Date(item.decision.decided_at).toLocaleString()}</small>}</span>
            <button className="secondary-btn" disabled={saving === item.key} onClick={() => void decide(item, 'open')}><RotateCcw size={13} />Reopen</button>
          </div> : reasonFor === item.key ? <div className="findings-reason">
            <input autoFocus value={reason} maxLength={2000} placeholder="Why is this not an issue? e.g. expected behaviour, test data problem" onChange={event => setReason(event.target.value)} />
            <button className="primary-btn" disabled={!reason.trim() || saving === item.key} onClick={() => void decide(item, 'not_issue', reason.trim())}>Save</button>
            <button className="secondary-btn" onClick={() => { setReasonFor(null); setReason('') }}>Cancel</button>
          </div> : <div className="findings-actions">
            <label className="findings-severity">Severity
              <select value={severity[item.key] || item.severity || ''} onChange={event => setSeverity(current => ({ ...current, [item.key]: event.target.value }))}>
                <option value="">Not rated</option>
                {SEVERITIES.map(level => <option key={level} value={level}>{severityLabel(level)}</option>)}
              </select></label>
            {DECISIONS.map(choice => {
              const Icon = choice.icon
              return <button key={choice.id} title={`${choice.label} ${choice.who}`} disabled={saving === item.key}
                className={item.suggested === choice.id ? 'primary-btn' : 'secondary-btn'}
                onClick={() => choice.id === 'not_issue' ? (setReasonFor(item.key), setReason('')) : void decide(item, choice.id)}>
                <Icon size={13} />{choice.label}</button>
            })}
            {item.suggested && <small className="muted">Suggested: {DECISIONS.find(d => d.id === item.suggested)?.label.toLowerCase()}</small>}
          </div>}
        </li>
      })}
    </ul>}
    {items.length > shown && <div><button className="secondary-btn" onClick={() => setShown(value => value + PAGE)}>Show more findings ({items.length - shown} left)</button></div>}
  </div>
}
