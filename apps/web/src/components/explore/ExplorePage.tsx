import { useCallback, useEffect, useMemo, useState } from 'react'
import { Check, Compass, FileText, Route, Square, X } from 'lucide-react'
import { API, request } from '../../lib/api'
import { useRunStop } from '../../lib/runs'
import type { Project } from '../../lib/types'
import { cx, severityLabel } from '../../lib/ui'
import { OPEN_PLAN_KEY } from '../flows/types'
import type { Screen } from '../Shell'

type Mutate = <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>

type MapScreen = {
  path: string; name: string; module?: string | null; buttons: string[]; tabs?: string[]; columns?: string[]
  fields: Array<{ label: string; options?: string[] | null; in_form?: boolean }>
}
type Starter = { key: string; title: string; module: string; screens: Array<{ path: string; name: string }>; checks: string[]; text: string; exists: boolean }
type Finding = { id: string; kind: string; title: string; detail: string; approval_status: string; payload: Record<string, unknown> }
type ExploreResult = { run_id: string; status: string; message: string; findings_created: number; visited_count?: number; queued_count?: number; report_docx_url: string }
type ExploreConfig = { environment_id?: string | null; demo_account?: string | null; login_role?: string | null; start_path?: string; max_screens?: number; max_minutes?: number; visited_count?: number; queued_count?: number }

const PROD_NAMES = new Set(['prod', 'production', 'live'])

export function ExplorePage({ active, busy, mutate, notify, onNavigate }: {
  active: Project | null
  busy: boolean
  mutate: Mutate
  notify: (text: string, kind?: 'success' | 'error') => void
  onNavigate: (screen: Screen) => void
}) {
  const projectId = active?.id || ''
  const envs = useMemo(() => (active?.environments || []).filter(env => env.base_url && env.is_allowlisted && !env.is_read_only && !PROD_NAMES.has(env.name.trim().toLowerCase())), [active])
  const [screens, setScreens] = useState<MapScreen[]>([])
  const [exploredAt, setExploredAt] = useState<string | null>(null)
  const [starters, setStarters] = useState<Starter[]>([])
  const [findings, setFindings] = useState<Finding[]>([])
  const [creds, setCreds] = useState<string[]>([])
  const [form, setForm] = useState({ environment_id: '', sign_in: 'none', demo_account: '', login_role: '', start_path: '/', max_screens: 25, max_minutes: 5 })
  const [progress, setProgress] = useState({ visited: 0, queued: 0 })
  const [exploring, setExploring] = useState(false)
  const [result, setResult] = useState<ExploreResult | null>(null)
  const [creating, setCreating] = useState<string | null>(null)
  const stop = useRunStop(projectId, 'explore', `/projects/${projectId}/agents/explorer/stop`)

  const load = useCallback(async () => {
    if (!projectId) return
    const [context, starterList, findingRows] = await Promise.all([
      request<{ screens: MapScreen[]; explored_at: string | null }>(`/projects/${projectId}/scenario-plans/context`).catch(() => null),
      request<{ starters: Starter[] }>(`/projects/${projectId}/scenario-plans/starters`).catch(() => null),
      request<Finding[]>(`/projects/${projectId}/agent-findings`).catch(() => [] as Finding[]),
    ])
    setScreens(context?.screens || [])
    setExploredAt(context?.explored_at || null)
    setStarters(starterList?.starters || [])
    setFindings(findingRows.filter(item => item.kind === 'exploratory'))
  }, [projectId])

  useEffect(() => { void load() }, [load])

  useEffect(() => {
    if (!projectId) return
    void Promise.all([
      request<ExploreConfig>(`/projects/${projectId}/explore/config`).catch(() => null),
      request<{ credential_names?: string[] }>(`/projects/${projectId}/credentials`).catch(() => ({ credential_names: [] as string[] })),
    ]).then(([saved, credList]) => {
      const names = credList.credential_names || []
      setCreds(names)
      if (saved) setProgress({ visited: saved.visited_count ?? 0, queued: saved.queued_count ?? 0 })
      setForm(current => ({
        environment_id: saved?.environment_id && envs.some(env => env.id === saved.environment_id) ? saved.environment_id : envs[0]?.id || '',
        sign_in: saved?.demo_account ? 'demo' : saved?.login_role || (!saved?.environment_id && names.length) ? 'role' : 'none',
        demo_account: saved?.demo_account || '',
        login_role: saved?.login_role || (!saved?.environment_id ? names[0] || '' : ''),
        start_path: saved?.start_path || current.start_path,
        max_screens: saved?.max_screens ?? current.max_screens,
        max_minutes: saved?.max_minutes ?? current.max_minutes,
      }))
    })
  }, [projectId, envs])

  if (!active) return <div className="empty-state panel"><h3>Choose a project first</h3><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>

  const payload = () => ({
    environment_id: form.environment_id,
    demo_account: form.sign_in === 'demo' ? form.demo_account.trim() || null : null,
    login_role: form.sign_in === 'role' ? form.login_role.trim() || null : null,
    start_path: form.start_path.trim() || '/',
    max_screens: form.max_screens,
    max_minutes: form.max_minutes,
  })
  const ready = Boolean(form.environment_id) && !(form.sign_in === 'demo' && !form.demo_account.trim()) && !(form.sign_in === 'role' && !form.login_role.trim())

  function startExplore(resume: boolean) {
    setExploring(true)
    stop.reset()
    setResult(null)
    void mutate(
      () => request<ExploreResult>(`/projects/${projectId}/agents/explorer/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...payload(), resume }) }),
      'Exploration finished. The screen map and starter flows below are updated.',
      done => { setResult(done); setProgress({ visited: done.visited_count ?? 0, queued: done.queued_count ?? 0 }); void load() },
    ).finally(() => setExploring(false))
  }

  function saveDefaults() {
    void mutate(() => request(`/projects/${projectId}/explore/config`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload()) }), 'Explorer settings saved.')
  }

  async function createStarter(starter: Starter) {
    setCreating(starter.key)
    try {
      const plan = await request<{ id: string }>(`/projects/${projectId}/scenario-plans/parse-text`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: starter.text }),
      })
      sessionStorage.setItem(OPEN_PLAN_KEY, plan.id)
      notify('Draft flow created. Review its steps and checks, then approve it.')
      onNavigate('flows')
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not create the draft', 'error')
    } finally { setCreating(null) }
  }

  function decide(finding: Finding, status: 'approved' | 'rejected') {
    void mutate(
      () => request(`/projects/${projectId}/agent-findings/${finding.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ approval_status: status }) }),
      status === 'approved' ? 'Finding confirmed.' : 'Finding dismissed.',
      () => setFindings(list => list.map(item => item.id === finding.id ? { ...item, approval_status: status } : item)),
    )
  }

  const modules = new Map<string, MapScreen[]>()
  for (const screen of screens) modules.set(screen.module || 'Other screens', [...(modules.get(screen.module || 'Other screens') || []), screen])
  const pending = findings.filter(item => item.approval_status === 'pending')
  const confirmed = findings.filter(item => item.approval_status === 'approved').length
  const fresh = starters.filter(item => !item.exists)

  return <div className="page-stack explore-page">
    <div className="page-heading"><div>
      <h2>Explore</h2>
      <p>PIOS walks your test website read-only and maps its screens. Flows then use the real names, and anything odd it sees becomes a finding for you to confirm.</p>
    </div></div>

    <section className="nb-card explore-run">
      <div className="explore-run-head">
        <div><h3><Compass size={16} /> Run the Explorer</h3>
          <small className="muted">{exploredAt ? `${screens.length} screen(s) mapped · last explored ${new Date(exploredAt).toLocaleString()}` : 'Not explored yet.'}
            {progress.queued > 0 ? ` · ${progress.queued} screen(s) still waiting` : ''}</small></div>
      </div>
      {envs.length === 0 ? <div className="empty-box">
        <div><strong>No test website yet.</strong> Add your QA or UAT address in Settings and sign in once. Production is never explored.</div>
        <button className="primary-btn" onClick={() => onNavigate('setup')}>Open Settings</button>
      </div> : <>
        <div className="explore-form-row">
          <label>Website
            <select value={form.environment_id} onChange={event => setForm({ ...form, environment_id: event.target.value })}>
              {envs.map(env => <option key={env.id} value={env.id}>{env.name} — {env.base_url}</option>)}
            </select></label>
          <label>Sign in with
            <select value={form.sign_in} onChange={event => setForm({ ...form, sign_in: event.target.value, login_role: event.target.value === 'role' && !form.login_role ? creds[0] || '' : form.login_role })}>
              <option value="none">Saved browser sign-in, or none</option>
              <option value="role" disabled={!creds.length}>Saved login{creds.length ? '' : ' (none yet)'}</option>
              <option value="demo">Demo account button</option>
            </select></label>
          {form.sign_in === 'role' && <label>Saved login
            <select value={form.login_role} onChange={event => setForm({ ...form, login_role: event.target.value })}>{creds.map(name => <option key={name} value={name}>{name}</option>)}</select></label>}
          {form.sign_in === 'demo' && <label>Demo account
            <input value={form.demo_account} placeholder="e.g. 9999000003" onChange={event => setForm({ ...form, demo_account: event.target.value })} /></label>}
          <label>Start at
            <input value={form.start_path} onChange={event => setForm({ ...form, start_path: event.target.value })} /></label>
        </div>
        <div className="explore-actions">
          {progress.queued > 0
            ? <button className="primary-btn" disabled={busy || !ready} onClick={() => startExplore(true)}><Compass size={14} />Continue ({progress.queued} left)</button>
            : <button className="primary-btn" disabled={busy || !ready} onClick={() => startExplore(false)}><Compass size={14} />{exploredAt ? 'Explore again' : 'Start exploring'}</button>}
          {exploring && <button className="reject-btn" disabled={stop.phase === 'stopping'} onClick={() => void stop.stop()}><Square size={13} />{stop.phase === 'stopping' ? 'Stopping…' : 'Stop'}</button>}
          <small className="muted">Read-only: every save request is blocked; logout, delete and export are never clicked.</small>
        </div>
        {exploring && <p className="quiet-note" role="status">{stop.phase !== 'idle' ? stop.message : `Exploring in a hidden browser… up to ${form.max_minutes} minutes.`}</p>}
        {!exploring && stop.phase === 'ended' && <p className="quiet-note" role="status">{stop.message}</p>}
        {result && <p className={result.status === 'COMPLETED' ? 'quiet-note' : 'flow-warn-text'}>{result.message} {result.findings_created} new finding(s). <a href={`${API}${result.report_docx_url}`} target="_blank" rel="noreferrer">Word report</a></p>}
        <details className="flow-more">
          <summary>More options <small className="muted">· limits, start fresh, save as default</small></summary>
          <div className="explore-form-row">
            <label>Max screens<input type="number" min={1} max={60} value={form.max_screens} onChange={event => setForm({ ...form, max_screens: Math.min(60, Math.max(1, Number(event.target.value) || 1)) })} /></label>
            <label>Max minutes<input type="number" min={1} max={8} value={form.max_minutes} onChange={event => setForm({ ...form, max_minutes: Math.min(8, Math.max(1, Number(event.target.value) || 1)) })} /></label>
          </div>
          <div className="explore-actions">
            {progress.queued > 0 && <button className="secondary-btn" disabled={busy || !ready} onClick={() => startExplore(false)}>Start fresh</button>}
            <button className="secondary-btn" disabled={busy || !form.environment_id} onClick={saveDefaults}>Save as default</button>
          </div>
        </details>
      </>}
    </section>

    {pending.length > 0 && <section className="nb-card">
      <div className="explore-run-head"><div><h3>Findings to confirm</h3>
        <small className="muted">{pending.length} waiting · {confirmed} confirmed. Only confirmed findings can later become defects.</small></div></div>
      <ul className="explore-findings">{pending.slice(0, 30).map(item => <li key={item.id}>
        <div>
          {typeof item.payload?.severity === 'string' && <span className={`agent-sev sev-${item.payload.severity}`}>{severityLabel(String(item.payload.severity))}</span>}
          <b>{item.title}</b>
          {item.detail && <small className="muted">{item.detail}</small>}
          {typeof item.payload?.run_id === 'string' && typeof item.payload?.screenshot === 'string' && <a className="muted" target="_blank" rel="noreferrer"
            href={`${API}/projects/${projectId}/explore/${item.payload.run_id}/files/${item.payload.screenshot}`}>Screenshot</a>}
        </div>
        <div className="explore-actions">
          <button className="approve-btn" disabled={busy} onClick={() => decide(item, 'approved')}><Check size={13} />Confirm</button>
          <button className="reject-btn" disabled={busy} onClick={() => decide(item, 'rejected')}><X size={13} />Dismiss</button>
        </div>
      </li>)}</ul>
    </section>}

    {starters.length > 0 && <section className="nb-card">
      <div className="explore-run-head"><div><h3><Route size={16} /> Starter flows</h3>
        <small className="muted">One read-only flow per module, built only from what the Explorer saw: each screen opens and shows its heading, lists are counted, filters are tried and rows checked where a matching column exists. Each is a draft you review and approve.</small></div></div>
      <ul className="explore-starters">{starters.map(item => <li key={item.key}>
        <div>
          <b>{item.title}</b>
          <small className="muted">{item.screens.map(screen => screen.name).join(' · ')}</small>
          <details><summary className="muted">{item.checks.length} check(s)</summary><ul>{item.checks.map((check, i) => <li key={i}>{check}</li>)}</ul></details>
        </div>
        {item.exists ? <button className="secondary-btn" onClick={() => onNavigate('flows')}>Already created · open flows</button>
          : <button className="primary-btn" disabled={creating !== null} onClick={() => void createStarter(item)}>{creating === item.key ? 'Creating…' : 'Create draft'}</button>}
      </li>)}</ul>
      {fresh.length === 0 && <small className="muted">All starters are created. Describe more tasks in End-to-End Flows.</small>}
    </section>}

    {screens.length > 0 && <details className="nb-card explore-map">
      <summary><h3><FileText size={16} /> What PIOS knows · {screens.length} screen(s) in {modules.size} module(s)</h3></summary>
      {[...modules.entries()].map(([module, items]) => <div key={module} className="explore-module">
        <h4>{module}</h4>
        <ul>{items.map(screen => {
          const filters = screen.fields.filter(field => !field.in_form && field.options?.length)
          return <li key={screen.path}>
            <details>
              <summary><b>{screen.name}</b> <code>{screen.path}</code>
                <small className="muted">{[screen.columns?.length ? `${screen.columns.length} columns` : '', filters.length ? `${filters.length} filters` : '', screen.buttons.length ? `${screen.buttons.length} buttons` : ''].filter(Boolean).join(' · ')}</small></summary>
              <div className={cx('explore-screen-facts')}>
                {screen.columns?.length ? <p><b>Columns:</b> {screen.columns.join(', ')}</p> : null}
                {filters.length ? <p><b>Filters:</b> {filters.map(field => `${field.label} (${(field.options || []).slice(0, 5).join(', ')}${(field.options || []).length > 5 ? '…' : ''})`).join('; ')}</p> : null}
                {screen.buttons.length ? <p><b>Buttons:</b> {screen.buttons.join(', ')}</p> : null}
              </div>
            </details>
          </li>
        })}</ul>
      </div>)}
    </details>}
  </div>
}
