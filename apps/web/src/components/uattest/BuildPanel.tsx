import { useState } from 'react'
import { message, send } from './types'

export type BuildKind = 'screens' | 'flows' | 'logic' | 'access'
type Summary = {
  total: number; kept: number; removed: number; did_not_fit: number; saves_data: number; questions: number
  kinds: Partial<Record<BuildKind, number>>; types: Record<string, number>; modules: Array<{ module: string; count: number }>
  sample: Array<{ title: string; module: string; role: string; kind: BuildKind; steps: string }>
  skipped: Array<{ kind: BuildKind; module: string; what: string; why: string }>
}

const KINDS: Array<[BuildKind, string, string]> = [
  ['screens', 'Screen checks', 'Every screen and tab opens. Forms save a complete entry and refuse wrong ones. Search, filters, export, speed and phone size work.'],
  ['flows', 'End-to-end flows', 'Follows the steps in your document with one QA-TEST record, switching roles on the way.'],
  ['logic', 'Business logic', 'Limits, calculations and links between modules from your document. Saved values stay the same.'],
  ['access', 'Role access', 'Each role gets only the screens and actions you confirmed on the Role access tab.'],
]

export function BuildPanel({ base, initial, disabled, notify, onDone, onClose, onTab }: {
  base: string; initial?: BuildKind[]; disabled: boolean; notify: (t: string, k?: 'success' | 'error') => void
  onDone: () => Promise<unknown>; onClose?: () => void; onTab: (t: 'plan' | 'map' | 'access') => void
}) {
  const [kinds, setKinds] = useState<Set<BuildKind>>(() => new Set(initial || ['screens', 'flows', 'logic', 'access']))
  const [depth, setDepth] = useState<'essential' | 'full'>('essential')
  const [preview, setPreview] = useState<Summary | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')

  async function build(asPreview: boolean) {
    setBusy(true); setProblem('')
    try {
      const result = await send<Summary>(`${base}/build`, 'POST', { kinds: KINDS.map(k => k[0]).filter(k => kinds.has(k)), depth, preview: asPreview })
      if (asPreview) setPreview(result)
      else {
        setPreview(null)
        notify(result.total ? `Created ${result.total} draft checks.` : 'The drafts are already up to date.')
        await onDone()
        onClose?.()
      }
    } catch (err) { setProblem(message(err, 'Could not create the checks')) } finally { setBusy(false) }
  }

  return <section className="nb-card ut-form" aria-label="Create checks">
    <div><h3>Create checks for me</h3>
      <p className="muted">PIOS writes draft checks from the site map, the test plan and the access rules. You review and approve them before anything runs.</p></div>
    <div className="ut-grid">{KINDS.map(([id, label, what]) => <label key={id} className="ut-choice">
      <input type="checkbox" checked={kinds.has(id)} onChange={e => {
        const next = new Set(kinds); if (e.target.checked) next.add(id); else next.delete(id); setKinds(next); setPreview(null)
      }} /><span><b>{label}</b><small className="muted">{what}</small></span></label>)}</div>
    <label className="field ut-narrow"><span>How deep</span><select value={depth} onChange={e => { setDepth(e.target.value as 'essential' | 'full'); setPreview(null) }}>
      <option value="essential">Essential: the main checks for each screen</option>
      <option value="full">Full: also unusual input, sorting, record pages and every screen on a phone</option></select></label>
    {problem && <div className="warn-box" role="alert">{problem}
      <div className="ut-actions"><button type="button" className="secondary-btn" onClick={() => onTab('map')}>Open Site map</button>
        <button type="button" className="secondary-btn" onClick={() => onTab('plan')}>Open Test plan</button></div></div>}
    {preview && <>
      <p><b>{preview.total} new draft checks.</b> {[
        preview.kept && `${preview.kept} existing checks stay as they are`, preview.removed && `${preview.removed} older drafts are replaced`,
        preview.saves_data && `${preview.saves_data} save QA-TEST data`, preview.questions && `${preview.questions} need an answer from you`,
        preview.did_not_fit && `${preview.did_not_fit} do not fit in this round`,
      ].filter(Boolean).join(', ')}</p>
      {preview.total > 0 && <>
        <div className="ut-chips">{KINDS.filter(([id]) => preview.kinds[id]).map(([id, label]) => <span key={id} className="ut-chip">{label}: {preview.kinds[id]}</span>)}
          {preview.modules.slice(0, 20).map(m => <span key={m.module} className="ut-chip">{m.module}: {m.count}</span>)}</div>
        <details className="ut-help"><summary>See the checks{preview.total > preview.sample.length ? ` (first ${preview.sample.length})` : ''}</summary>
          <ul className="uat-lines ut-scroll">{preview.sample.map((s, i) => <li key={i}>{s.title} <small className="muted">{s.role}</small></li>)}</ul></details>
      </>}
      {preview.skipped.length > 0 && <details className="ut-help"><summary>Left for you ({preview.skipped.length})</summary>
        <ul className="uat-lines ut-scroll">{preview.skipped.map((s, i) => <li key={i}><b>{s.what}</b>{s.module && !s.what.startsWith(s.module) ? ` in ${s.module}` : ''}: {s.why}.
          {s.kind === 'access' && !s.module && <button type="button" className="uat-cell" onClick={() => onTab('access')}>Open Role access</button>}</li>)}</ul></details>}
    </>}
    <div className="ut-actions">
      {preview && (preview.total > 0 || preview.removed > 0) && <button className="primary-btn" disabled={busy || disabled} onClick={() => void build(false)}>{busy ? 'Creating…' : preview.total ? `Create ${preview.total} drafts` : 'Update drafts'}</button>}
      <button className={preview ? 'secondary-btn' : 'primary-btn'} disabled={busy || disabled || !kinds.size} onClick={() => void build(true)}>{busy && !preview ? 'Working…' : 'Preview'}</button>
      {onClose && <button className="secondary-btn" onClick={onClose}>Cancel</button>}
    </div>
  </section>
}
