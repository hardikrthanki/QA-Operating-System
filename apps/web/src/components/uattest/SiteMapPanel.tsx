import { useCallback, useEffect, useMemo, useState } from 'react'
import { request } from '../../lib/api'
import { cx } from '../../lib/ui'
import { message, send } from './types'
import type { RoundDetail, Setup } from './types'

type ScreenRow = {
  key: string; path: string; title: string; menu: string[]; kind: string; via: string; error: string | null; denied: string | null
  actions: number; forms: number; tabs: number; fields: number
}
type RoleMap = {
  role: string; status: string; login: { status: string; detail: string } | null; limit: string | null; fatal: string | null
  current: string | null; waiting: number; screens: ScreenRow[]; menus: Array<{ menu: string[]; items: string[] }>
  problems: Array<{ where: string; what: string }>; blocked_writes: number; blocked_write_urls: string[]
}
type SiteMap = { status: string; detail: string; environment: string; base_url: string; started_at: string; finished_at?: string; pausing: boolean; roles: RoleMap[] }
type Field = {
  label: string; type: string; required: boolean; disabled?: boolean; read_only?: boolean; max_length?: number; min_length?: number
  min?: string; max?: string; step?: string; pattern?: string; accept?: string; options?: string[]
}
type Action = { label: string; disabled?: boolean; menu?: boolean; items?: string[] }
type List = { columns: string[]; rows: number }
type Form = { opener: string; kind: string; title?: string; path?: string; tab?: string; note?: string; fields: Field[]; buttons?: string[]; steps?: Array<{ name: string; fields: string[] }>; step_names?: string[] }
type Screen = {
  key: string; path: string; landed?: string; title: string; menu: string[]; via: string; kind: string; error?: string; denied?: string; ms?: number
  actions?: Action[]; row_actions?: string[]; fields?: Field[]; lists?: List[]; search?: boolean; pagination?: boolean
  tabs: Array<{ name: string; selected?: boolean; path?: string; error?: string; actions?: Action[]; lists?: List[]; fields?: Field[] }>
  forms: Form[]; requests: Array<{ request: string; status: number }>; blocked?: string[]
  row_detail?: { title: string; actions: string[]; fields: Field[] }
}

type MapChange = { role: string; change: 'new' | 'changed' | 'missing'; key: string; path: string; title: string; details: string[]; checks: string[] }
const CHANGE: Record<MapChange['change'], string> = { new: 'New', changed: 'Changed', missing: 'Gone' }

const MAP_STATUS: Record<string, string> = {
  running: 'Mapping', paused: 'Paused', finished: 'Finished', partial: 'Finished with gaps', failed: 'Stopped with an error',
  interrupted: 'Interrupted', waiting: 'Waiting', blocked: 'Could not sign in', limit: 'Limit reached',
}
const FORM_KIND: Record<string, string> = { dialog: 'Dialog', page: 'Full page', inline: 'On the same page', steps: 'Multi-step', immediate: 'Saves straight away' }
const KIND: Record<string, string> = { page: 'Page', list: 'List', detail: 'Sample detail' }
const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function SiteMapPanel({ base, round, setup, notify, onTab, onChange }: {
  base: string; round: RoundDetail; setup: Setup; notify: (t: string, k?: 'success' | 'error') => void; onTab: (t: 'plan' | 'roles' | 'settings') => void; onChange: () => Promise<unknown>
}) {
  const [map, setMap] = useState<SiteMap | null | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(setup.roles.map(r => r.name)))
  const [role, setRole] = useState('')
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState('')
  const [screen, setScreen] = useState<Screen | null>(null)
  const [view, setView] = useState<'role' | 'compare'>('role')
  const [shown, setShown] = useState(80)

  const load = useCallback(async () => { setMap((await request<{ site_map: SiteMap | null }>(`${base}/site-map`)).site_map) }, [base])
  useEffect(() => { load().catch(err => { setMap(null); notify(message(err, 'Could not load the site map'), 'error') }) }, [load])
  const running = map?.status === 'running'
  useEffect(() => { if (map !== undefined) onChange().catch(() => undefined) }, [map?.status, onChange])
  const [changes, setChanges] = useState<MapChange[] | null>(null)
  useEffect(() => {
    if (!map || running) return
    request<{ changes: MapChange[] | null }>(`${base}/site-map/changes`).then(r => setChanges(r.changes)).catch(() => setChanges(null))
  }, [base, running, map?.finished_at])
  useEffect(() => {
    if (!running) return
    const t = window.setInterval(() => { load().catch(() => undefined) }, 3000)
    return () => window.clearInterval(t)
  }, [running, load])

  const current = map?.roles.find(r => r.role === role) || map?.roles[0]
  useEffect(() => {
    setScreen(null)
    if (!open || !current) return
    let live = true
    request<Screen>(`${base}/site-map/screen?role=${encodeURIComponent(current.role)}&key=${encodeURIComponent(open)}`)
      .then(s => { if (live) setScreen(s) }).catch(err => notify(message(err, 'Could not load this screen'), 'error'))
    return () => { live = false }
  }, [open, current?.role, base])

  const groups = useMemo(() => {
    const needle = search.trim().toLowerCase()
    const out = new Map<string, ScreenRow[]>()
    for (const s of current?.screens || []) {
      if (needle && !`${s.title} ${s.path} ${s.menu.join(' ')}`.toLowerCase().includes(needle)) continue
      const g = s.menu[0] || 'Other screens'
      out.set(g, [...(out.get(g) || []), s])
    }
    return Array.from(out.entries())
  }, [current, search])

  async function act(work: () => Promise<unknown>, done?: string) {
    setBusy(true)
    try { await work(); await load(); if (done) notify(done) }
    catch (err) { notify(message(err, 'That did not work'), 'error') }
    finally { setBusy(false) }
  }
  const start = (resume: boolean) => {
    if (!resume && map && !window.confirm('Map the website again from the start? The current site map will be replaced.')) return
    setOpen('')
    void act(() => send(`${base}/site-map`, 'POST', { roles: Array.from(chosen), resume }), resume ? 'Mapping resumed.' : 'Mapping the website in the background.')
  }

  if (map === undefined) return <p className="muted">Loading the site map…</p>
  const resumable = map && !running && map.roles.some(r => r.status !== 'finished')
  const total = map?.roles.reduce((n, r) => n + r.screens.length, 0) || 0
  let budget = shown

  return <>
    <section className="nb-card ut-form">
      <div className="ut-head">
        <div><h3>Site map{map ? ` of ${map.environment}` : ''}</h3>
          <small className="muted">{map ? `${MAP_STATUS[map.status] || map.status} · ${total} screens across ${map.roles.length} roles` : 'Not mapped yet'}</small></div>
        <div className="ut-actions">
          {running && <button className="secondary-btn" disabled={busy || map.pausing} onClick={() => void act(() => send(`${base}/site-map/pause`, 'POST'))}>{map.pausing ? 'Pausing…' : 'Pause'}</button>}
          {resumable && <button className="primary-btn" disabled={busy} onClick={() => start(true)}>Resume mapping</button>}
          {map && !running && <button className="reject-btn" disabled={busy} onClick={() => { if (window.confirm('Delete this site map?')) void act(() => send(`${base}/site-map`, 'DELETE'), 'Site map deleted.') }}>Delete map</button>}
        </div>
      </div>
      <p className="muted">PIOS signs in as each role and opens every menu, submenu, tab and list it can reach, plus one sample record from each list. It records the actions, forms, fields and data requests. Nothing is saved on the website.</p>
      {map?.detail && !running && <small className="muted">{map.detail}</small>}
      {map?.status === 'interrupted' && <div className="warn-box">PIOS stopped while mapping. Screens already mapped are kept; resume to carry on.</div>}
      {!round.environment_id ? <div className="ut-actions"><span className="ut-problem">Choose the test website for this round first.</span>
        <button className="secondary-btn" onClick={() => onTab('settings')}>Round settings</button></div>
        : setup.roles.length === 0 ? <div className="ut-actions"><span className="ut-problem">Add the roles to map first.</span>
          <button className="secondary-btn" onClick={() => onTab('roles')}>Set up roles</button></div>
        : !running && <div className="ut-actions">
          {setup.roles.map(r => <label key={r.name} className="flow-toggle"><input type="checkbox" checked={chosen.has(r.name)} onChange={e => {
            const next = new Set(chosen); if (e.target.checked) next.add(r.name); else next.delete(r.name); setChosen(next)
          }} /><span>{r.name}</span></label>)}
          <button className={map ? 'secondary-btn' : 'primary-btn'} disabled={busy || !chosen.size || round.status === 'running'} onClick={() => start(false)}>{map ? 'Map again' : 'Map the website'}</button>
        </div>}
      {round.status === 'running' && <small className="ut-problem">Wait for the round to finish before mapping.</small>}
    </section>

    {map && !running && changes && <details className="nb-card ut-help" open={changes.length > 0}><summary>Changed since the last map ({changes.length})</summary>
      {changes.length === 0 ? <p className="muted">The screens are the same as last time.</p> : <>
        <p className="muted">Create checks again on the Checks step to cover new screens and refresh the drafts.</p>
        <ul className="uat-lines ut-scroll">{changes.map((c, i) => <li key={i}><span className={`status-badge ${c.change === 'missing' ? 'danger' : c.change === 'new' ? 'success' : 'warning'}`}>{CHANGE[c.change]}</span> <b>{c.title}</b> as {c.role}
          {c.details.length > 0 && <>: {c.details.join('. ')}</>}{c.checks.length > 0 && <small className="muted"> Used by {c.checks.slice(0, 6).join(', ')}{c.checks.length > 6 ? ` and ${c.checks.length - 6} more` : ''}</small>}</li>)}</ul></>}
    </details>}

    {map && current && <>
      <div className="uat-tiles">{map.roles.map(r => <button key={r.role} className={cx('uat-tile', view === 'role' && r.role === current.role && 'ut-tile-on')}
        aria-pressed={view === 'role' && r.role === current.role} onClick={() => { setRole(r.role); setView('role'); setOpen(''); setShown(80) }}>
        <b>{r.screens.length}</b><span>{r.role}</span><small className="muted">{MAP_STATUS[r.status] || r.status}{r.waiting ? ` · ${r.waiting} to go` : ''}</small></button>)}</div>
      {map.roles.length > 1 && <div className="ut-actions">
        <button className={cx('flow-chip', view === 'role' && 'active')} onClick={() => setView('role')}>One role</button>
        <button className={cx('flow-chip', view === 'compare' && 'active')} onClick={() => setView('compare')}>Compare roles</button>
        {total > 0 && <button className="secondary-btn" onClick={() => onTab('plan')}>See matches in the test plan</button>}
      </div>}
      {view === 'compare' ? <Compare map={map} /> : <>
        {current.login?.status === 'BLOCKED' && <div className="warn-box">{current.login.detail}</div>}
        {current.fatal && <div className="warn-box">{current.fatal}</div>}
        {current.limit && <div className="warn-box">{current.limit}</div>}
        {current.status === 'running' && current.current && <small className="muted" role="status">Now mapping {current.current}</small>}
        {current.problems.length > 0 && <details className="nb-card ut-help"><summary>Could not be opened ({current.problems.length})</summary>
          <ul className="uat-lines ut-scroll">{current.problems.map((p, i) => <li key={i}><b>{p.where}</b>: {p.what}</li>)}</ul></details>}
        {current.blocked_writes > 0 && <details className="ut-help"><summary>Save requests blocked while mapping ({current.blocked_writes})</summary>
          <p className="muted">If one of these only loads data, add it as a read request in the project's test profile and map again.</p>
          <ul className="uat-lines">{current.blocked_write_urls.map(u => <li key={u}><code>{u}</code></li>)}</ul></details>}
        {current.screens.length === 0 ? <div className="empty-box">{current.status === 'running' ? 'Reading the menus…' : 'No screens mapped for this role yet.'}</div> : <>
          <div className="uat-filters"><input type="search" aria-label="Search screens" placeholder="Search screens" value={search} onChange={e => setSearch(e.target.value)} /></div>
          {groups.length === 0 && <div className="empty-box">No screens match.</div>}
          {groups.map(([g, rows]) => {
            const take = rows.slice(0, Math.max(0, budget)); budget -= take.length
            if (!take.length) return null
            return <section key={g} className="ut-copy"><h3 className="uat-label">{g} ({rows.length})</h3>
              <ul className="findings-list">{take.map(s => <li key={s.key} className="nb-card findings-item uat-check">
                <button className="uat-check-head" aria-expanded={open === s.key} onClick={() => setOpen(open === s.key ? '' : s.key)}>
                  <span className="findings-meta">
                    <span className={`status-badge ${s.error ? 'danger' : s.denied ? 'warning' : 'muted'}`}>{s.error ? 'Error' : s.denied ? 'No access' : KIND[s.kind] || s.kind}</span>
                    <small className="muted">{s.menu.length ? s.menu.join(' › ') : s.via} · {s.path}</small>
                  </span>
                  <span className="uat-check-title"><b className="findings-title">{s.title}</b><small>{open === s.key ? 'Hide' : 'Details'}</small></span>
                </button>
                <small className="muted">{[count(s.actions, 'action'), s.forms && count(s.forms, 'form'), s.tabs && count(s.tabs, 'tab'), s.fields && count(s.fields, 'field')].filter(Boolean).join(' · ')}</small>
                {open === s.key && (screen ? <ScreenDetail s={screen} /> : <small className="muted">Loading…</small>)}
              </li>)}</ul></section>
          })}
          {groups.reduce((n, [, r]) => n + r.length, 0) > shown && <div><button className="secondary-btn" onClick={() => setShown(n => n + 80)}>Show more screens</button></div>}
        </>}
      </>}
    </>}
  </>
}

function Compare({ map }: { map: SiteMap }) {
  const rows = new Map<string, { title: string; path: string; roles: Map<string, ScreenRow> }>()
  for (const r of map.roles) for (const s of r.screens) {
    const row = rows.get(s.key) || { title: s.title, path: s.path, roles: new Map() }
    row.roles.set(r.role, s); rows.set(s.key, row)
  }
  return <section className="nb-card uat-table-wrap"><table className="uat-table">
    <thead><tr><th>Screen</th>{map.roles.map(r => <th key={r.role}>{r.role}</th>)}</tr></thead>
    <tbody>{Array.from(rows.entries()).map(([k, row]) => <tr key={k}><td>{row.title}<br /><small className="muted">{row.path}</small></td>
      {map.roles.map(r => { const s = row.roles.get(r.role); return <td key={r.role}>{!s ? '—' : s.error ? 'Error' : s.denied ? 'No access' : count(s.actions, 'action')}</td> })}</tr>)}</tbody>
  </table></section>
}

function Actions({ list }: { list: Action[] }) {
  return <div className="ut-chips">{list.map(a => <span key={a.label} className={cx('ut-chip', a.disabled && 'ut-off')} title={a.disabled ? 'Disabled' : undefined}>
    {a.label}{a.items?.length ? `: ${a.items.join(', ')}` : ''}</span>)}</div>
}

function Fields({ list }: { list: Field[] }) {
  const limits = (f: Field) => [
    f.min_length !== undefined && `at least ${f.min_length} characters`, f.max_length !== undefined && `up to ${f.max_length} characters`,
    f.min !== undefined && `min ${f.min}`, f.max !== undefined && `max ${f.max}`, f.step && `step ${f.step}`, f.pattern && `pattern ${f.pattern}`,
    f.accept && `accepts ${f.accept}`, f.disabled && 'disabled', f.read_only && 'read only',
  ].filter(Boolean).join(', ')
  return <div className="uat-table-wrap"><table className="uat-table">
    <thead><tr><th>Field</th><th>Type</th><th>Required</th><th>Limits</th><th>Choices</th></tr></thead>
    <tbody>{list.map((f, i) => <tr key={i}><td>{f.label}</td><td>{f.type}</td><td>{f.required ? 'Yes' : 'No'}</td><td>{limits(f) || '—'}</td>
      <td>{f.options?.length ? f.options.join(', ') : '—'}</td></tr>)}</tbody></table></div>
}

function Lists({ list }: { list: List[] }) {
  return <>{list.map((l, i) => <p key={i} className="findings-detail"><b>List:</b> {l.columns.join(', ') || 'No column names'} · {l.rows} rows shown</p>)}</>
}

function ScreenDetail({ s }: { s: Screen }) {
  return <div className="uat-check-body ut-copy">
    {s.error && <div className="warn-box">{s.error}</div>}
    {s.denied && <div className="warn-box">The screen says "{s.denied}".</div>}
    <small className="muted">Found through {s.via}{s.landed ? ` · opened ${s.path} and landed on ${s.landed}` : ''}{s.search ? ' · has search' : ''}{s.pagination ? ' · has pages' : ''}</small>
    {!!s.actions?.length && <><b className="uat-label">Actions</b><Actions list={s.actions} /></>}
    {!!s.row_actions?.length && <><b className="uat-label">Row actions</b><Actions list={s.row_actions.map(label => ({ label }))} /></>}
    <Lists list={s.lists || []} />
    {s.row_detail && <p className="findings-detail"><b>Opening a row shows:</b> {s.row_detail.title || 'a dialog'}{s.row_detail.actions.length ? ` · ${s.row_detail.actions.join(', ')}` : ''}</p>}
    {!!s.fields?.length && <><b className="uat-label">Fields on the screen</b><Fields list={s.fields} /></>}
    {s.forms.map((f, i) => <details key={i} className="ut-help" open={i === 0}><summary>Form: {f.opener} · {FORM_KIND[f.kind] || f.kind}{f.tab ? ` · ${f.tab} tab` : ''}</summary>
      {f.path && <small className="muted">{f.path}</small>}
      {f.note && <small className="ut-problem">{f.note}</small>}
      {f.steps && <small className="muted">Steps: {(f.step_names?.length ? f.step_names : f.steps.map(x => x.name)).join(' → ')}</small>}
      {f.fields.length > 0 && <Fields list={f.fields} />}
      {!!f.buttons?.length && <small className="muted">Buttons: {f.buttons.join(', ')}</small>}
    </details>)}
    {s.tabs.length > 0 && <><b className="uat-label">Tabs</b>{s.tabs.map(t => <details key={t.name} className="ut-help"><summary>{t.name}{t.selected ? ' (opens first)' : ''}</summary>
      {t.error && <small className="ut-problem">{t.error}</small>}
      {t.path && <small className="muted">{t.path}</small>}
      {!!t.actions?.length && <Actions list={t.actions} />}
      <Lists list={t.lists || []} />
      {!!t.fields?.length && <Fields list={t.fields} />}
      {t.selected && <small className="muted">Shown above as the screen itself.</small>}
    </details>)}</>}
    {s.requests.length > 0 && <details className="ut-help"><summary>Data requests ({s.requests.length})</summary>
      <ul className="uat-lines">{s.requests.map(r => <li key={r.request}><code>{r.request}</code> <small className={r.status >= 400 ? 'ut-problem' : 'muted'}>{r.status}</small></li>)}</ul></details>}
    {!!s.blocked?.length && <small className="muted">Blocked while mapping: {s.blocked.join(', ')}</small>}
  </div>
}
