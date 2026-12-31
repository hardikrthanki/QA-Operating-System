import { useEffect, useState } from 'react'
import { API, request } from '../../lib/api'
import { cx } from '../../lib/ui'
import { RESULT_LABELS } from '../uat/types'
import type { UatResult } from '../uat/types'
import { message, send } from './types'
import type { Check, Severity } from './types'

const RESULTS: UatResult[] = ['pass', 'fail', 'improve', 'info', 'blocked']
const SEVERITIES: Severity[] = ['critical', 'high', 'medium', 'low']

export function ReviewPanel({ base, check, notify, onSaved, onNext }: {
  base: string; check: Check; notify: (text: string, kind?: 'success' | 'error') => void
  onSaved: () => Promise<void> | void; onNext?: () => void
}) {
  const [full, setFull] = useState<Check | null>(null)
  const [result, setResult] = useState<UatResult | ''>('')
  const [severity, setSeverity] = useState<Severity | ''>('')
  const [actual, setActual] = useState('')
  const [suggestion, setSuggestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [hint, setHint] = useState('')

  useEffect(() => {
    let live = true
    setFull(null); setHint('')
    request<Check>(`${base}/checks/${check.id}`).then(row => {
      if (!live) return
      setFull(row)
      setResult(row.review.result || (row.run.status === 'FAIL' ? 'fail' : ''))
      setSeverity(row.review.severity || '')
      setActual(row.review.actual || '')
      setSuggestion(row.review.suggestion || '')
    }).catch(err => notify(message(err, 'Could not load this check'), 'error'))
    return () => { live = false }
  }, [base, check.id, check.run.finished_at])

  if (!full) return <p className="muted">Loading result…</p>
  const rated = result === 'fail' || result === 'improve'

  async function save() {
    if (!result) return
    setBusy(true)
    try {
      await send(`${base}/checks/${check.id}/review`, 'PUT', { result, severity: rated && severity ? severity : null, actual, suggestion })
      notify(`Saved the result for ${check.ref}.`)
      await onSaved()
      onNext?.()
    } catch (err) { notify(message(err, 'Could not save the result'), 'error') } finally { setBusy(false) }
  }

  async function suggest() {
    setBusy(true)
    try {
      const s = await send<{ result: UatResult; severity: Severity | null; actual: string; suggestion: string }>(`${base}/checks/${check.id}/suggest`, 'POST')
      setResult(s.result); setSeverity(s.severity || ''); if (s.actual) setActual(s.actual); setSuggestion(s.suggestion)
      setHint('Filled in from the local AI model. Check it before saving.')
    } catch (err) { notify(message(err, 'No suggestion available'), 'error') } finally { setBusy(false) }
  }

  return <div className="ut-review">
    <div className="ut-evidence">
      {full.definition.expected && <p className="findings-detail"><b>Expected:</b> {full.definition.expected}</p>}
      {(full.run.signals || []).length > 0 && <div className="warn-box"><b>Worth a look</b><ul className="uat-lines">{full.run.signals!.map(s => <li key={s}>{s}</li>)}</ul></div>}
      {(full.run.steps || []).map(step => <details key={step.index} className="ut-step" open={step.status !== 'PASS' || (full.run.steps || []).length === 1}>
        <summary><span className={cx('status-badge', step.status === 'PASS' ? 'success' : step.status === 'FAIL' ? 'danger' : 'warning')}>{step.status.replace('_', ' ')}</span> {step.name}{step.role ? ` · ${step.role}` : ''}</summary>
        {step.error && <p className="findings-detail">{step.error}</p>}
        <ul className="ut-checks">{step.checks.map((c, i) => <li key={i} className={c.result === 'FAIL' ? 'bad' : ''}>
          <b>{c.result === 'PASS' ? '✓' : c.result === 'FAIL' ? '✗' : '•'}</b> {c.label} <small className="muted">{c.detail}</small></li>)}</ul>
        {step.capture && <div className="ut-capture">
          {step.capture.messages.length > 0 && <p><b>Messages:</b> {step.capture.messages.join(' | ')}</p>}
          {step.capture.buttons.length > 0 && <p><b>Buttons:</b> {step.capture.buttons.join(', ')}</p>}
          {step.capture.fields.length > 0 && <p><b>Fields:</b> {step.capture.fields.join(', ')}</p>}
          {step.capture.menu.length > 0 && <p><b>Menu:</b> {step.capture.menu.join(', ')}</p>}
          <pre>{step.capture.text}</pre>
        </div>}
      </details>)}
      {(full.run.screenshots || []).length > 0 && <div className="uat-shots">{full.run.screenshots!.map(shot => {
        const src = `${API}${base}/checks/${check.id}/screenshots/${encodeURIComponent(shot.file)}?v=${encodeURIComponent(full.run.finished_at || '')}`
        return <a key={shot.file} href={src} target="_blank" rel="noreferrer" title={shot.label}><img src={src} alt={shot.label} loading="lazy" /></a>
      })}</div>}
      {full.run.log && <details className="ut-help"><summary>Full log</summary><pre className="ut-log">{full.run.log}</pre></details>}
    </div>
    <div className="ut-verdict">
      <b className="uat-label">Result</b>
      <div className="findings-tabs">{RESULTS.map(r => <button key={r} type="button" className={cx('flow-chip', result === r && 'active')} aria-pressed={result === r} onClick={() => setResult(r)}>{RESULT_LABELS[r]}</button>)}</div>
      {rated && <label className="field"><span>Priority</span><select value={severity} onChange={e => setSeverity(e.target.value as Severity | '')}>
        <option value="">Not rated</option>{SEVERITIES.map(s => <option key={s} value={s}>{s[0].toUpperCase() + s.slice(1)}</option>)}</select></label>}
      <label className="field"><span>What happened</span><textarea rows={4} maxLength={4000} value={actual} onChange={e => setActual(e.target.value)} /></label>
      <label className="field"><span>Suggested action</span><textarea rows={3} maxLength={2000} value={suggestion} onChange={e => setSuggestion(e.target.value)} /></label>
      {hint && <small className="muted">{hint}</small>}
      <div className="ut-actions">
        <button className="approve-btn" disabled={busy || !result} onClick={() => void save()}>{onNext ? 'Save and next' : 'Save result'}</button>
        <button className="secondary-btn" disabled={busy} onClick={() => void suggest()}>Suggest with local AI</button>
      </div>
    </div>
  </div>
}
