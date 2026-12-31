import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Plus } from 'lucide-react'
import { request } from '../../lib/api'
import { cx } from '../../lib/ui'
import { message, send } from './types'
import type { Setup } from './types'

type Section = 'tests' | 'rules' | 'dependencies' | 'questions'
type Status = 'open' | 'accepted' | 'rejected'
type ItemInput = {
  module: string; title: string; detail: string; who: string; where: string; expected: string; kind: string
  needs: string[]; affects: string[]; how_to_test: string; answer: string; screen: string | null
}
type Item = ItemInput & {
  id: string; section: Section; source_ref: string; source_place: string; source_line: string; status: Status; edited: boolean
  matches: Array<{ path: string; title: string; roles: string[] }>
}
type Plan = {
  source_id: string; source_name: string; created_at: string; summary: string; items: Item[]
  role_map: Record<string, string>; roles_confirmed: boolean; has_site_map: boolean
  document_roles: Array<{ name: string; count: number; role: string }>
  counts: Record<Section, Record<Status, number> & { total: number }>
}
type Source = { id: string; file_name: string; version: number; imported_at: string }

const SECTIONS: Array<[Section, string, string]> = [
  ['tests', 'What to test', 'Modules, features and workflow steps, with who does each one and how it should end.'],
  ['rules', 'Business rules', 'Conditions, limits, calculations, approvals and who may do what.'],
  ['dependencies', 'Dependencies', 'What must exist first, and which other modules a change affects.'],
  ['questions', 'Gaps and questions', 'Things the document leaves open. Record the answer when you have it.'],
]
const STATUS: Record<Status, [string, string]> = { open: ['To review', 'warning'], accepted: ['Accepted', 'success'], rejected: ['Rejected', 'muted'] }
const PAGE = 40
const blank: ItemInput = { module: '', title: '', detail: '', who: '', where: '', expected: '', kind: '', needs: [], affects: [], how_to_test: '', answer: '', screen: null }
const toInput = (i: Item): ItemInput => Object.fromEntries(Object.keys(blank).map(k => [k, i[k as keyof ItemInput]])) as ItemInput

export function PlanPanel({ projectId, base, setup, notify, onTab, onChange }: {
  projectId: string; base: string; setup: Setup; notify: (t: string, k?: 'success' | 'error') => void; onTab: (t: 'map' | 'roles') => void; onChange: () => Promise<unknown>
}) {
  const [plan, setPlan] = useState<Plan | null | undefined>(undefined)
  const [sources, setSources] = useState<Source[]>([])
  const [sourceId, setSourceId] = useState('')
  const [choosing, setChoosing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [section, setSection] = useState<Section>('tests')
  const [module, setModule] = useState('')
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState('')
  const [editing, setEditing] = useState<{ id?: string; value: ItemInput } | null>(null)
  const [shown, setShown] = useState(PAGE)
  const [rolesOpen, setRolesOpen] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  const loadSources = useCallback(async () => {
    const rows = await request<Source[]>(`/projects/${projectId}/sources`)
    setSources(rows); setSourceId(id => id || rows[0]?.id || '')
  }, [projectId])
  useEffect(() => {
    request<{ plan: Plan | null }>(`${base}/plan`).then(r => setPlan(r.plan)).catch(err => { setPlan(null); notify(message(err, 'Could not load the test plan'), 'error') })
    loadSources().catch(() => setSources([]))
  }, [base, loadSources])
  useEffect(() => { setShown(PAGE); setOpen('') }, [section, module, status, search])

  async function act(work: () => Promise<{ plan: Plan | null }>, done?: string) {
    setBusy(true)
    try { const r = await work(); setPlan(r.plan); if (done) notify(done); onChange().catch(() => undefined); return true }
    catch (err) { notify(message(err, 'That did not work'), 'error'); return false }
    finally { setBusy(false) }
  }
  async function build(id: string) {
    if (plan && !window.confirm('Replace this test plan? Your edits and decisions in it will be lost.')) return
    if (await act(() => send(`${base}/plan`, 'POST', { source_id: id }), 'Test plan created from the document.')) { setChoosing(false); setSection('tests'); setModule(''); setStatus(''); setSearch(''); setEditing(null) }
  }
  async function uploadDoc(file: File) {
    const body = new FormData(); body.append('file', file); body.append('mode', 'new_document')
    setBusy(true)
    try {
      const src = await request<Source>(`/projects/${projectId}/sources`, { method: 'POST', body })
      await loadSources(); setSourceId(src.id); setBusy(false); await build(src.id)
    } catch (err) { notify(message(err, 'Could not upload the document'), 'error'); setBusy(false) }
  }

  const items = plan?.items || []
  const inSection = useMemo(() => items.filter(i => i.section === section), [items, section])
  const modules = useMemo(() => Array.from(new Set(inSection.map(i => i.module).filter(Boolean))), [inSection])
  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return inSection.filter(i => (!module || i.module === module) && (!status || i.status === status)
      && (!needle || `${i.id} ${i.title} ${i.detail} ${i.who} ${i.kind}`.toLowerCase().includes(needle)))
  }, [inSection, module, status, search])

  if (plan === undefined) return <p className="muted">Loading the test plan…</p>

  const chooser = <section className="nb-card ut-form">
    <h3>{plan ? 'Use another document' : 'Build a test plan from a document'}</h3>
    <p className="muted">PIOS reads the document and lists what to test, the business rules, the dependencies and anything left unclear. You review each item before it is used.</p>
    <div className="uat-filters">
      <select aria-label="Project document" value={sourceId} onChange={e => setSourceId(e.target.value)}>
        <option value="">{sources.length ? 'Choose a project document' : 'No documents in this project yet'}</option>
        {sources.map(s => <option key={s.id} value={s.id}>{s.file_name}{s.version > 1 ? ` (version ${s.version})` : ''}</option>)}
      </select>
      <button className="primary-btn" disabled={busy || !sourceId} onClick={() => void build(sourceId)}>{busy ? 'Reading…' : 'Create test plan'}</button>
      <input ref={picker} type="file" hidden accept=".docx,.xlsx,.xlsm,.csv,.txt,.md" aria-label="Document to upload" onChange={e => {
        const f = e.target.files?.[0]; e.target.value = ''; if (f) void uploadDoc(f)
      }} />
      <button className="secondary-btn" disabled={busy} onClick={() => picker.current?.click()}>Upload a document</button>
      {plan && <button className="secondary-btn" onClick={() => setChoosing(false)}>Cancel</button>}
    </div>
    <small className="muted">Word, Excel, CSV, text or Markdown, up to 20 MB. Uploaded documents are also added to the project's documents.</small>
  </section>

  if (!plan) return chooser

  const review = (ids: string[], next: Status) => act(() => send(`${base}/plan/status`, 'POST', { ids, status: next }))
  const waiting = filtered.filter(i => i.status === 'open')
  const roleOf = (who: string) => Array.from(new Set(who.split(/\s*(?:\/|,|\+| and )\s*/).map(r => plan.document_roles.find(d => d.name.toLowerCase() === r.trim().replace(/\.$/, '').toLowerCase())?.role).filter(Boolean)))
  const save = async (value: ItemInput) => {
    const id = editing?.id
    const ok = await act(() => id ? send(`${base}/plan/items/${id}`, 'PUT', value) : send(`${base}/plan/items`, 'POST', { ...value, section }), 'Saved.')
    if (ok) setEditing(null)
  }

  return <>
    <section className="nb-card ut-form">
      <div className="ut-head">
        <div><h3>Test plan from {plan.source_name}</h3><small className="muted">Created {new Date(plan.created_at).toLocaleString()}</small></div>
        <div className="ut-actions">
          <button className="secondary-btn" disabled={busy} onClick={() => setChoosing(true)}>Change document</button>
          <button className="reject-btn" disabled={busy} onClick={() => { if (window.confirm('Delete this test plan?')) void act(() => send(`${base}/plan`, 'DELETE'), 'Test plan deleted.') }}>Delete plan</button>
        </div>
      </div>
      <details className="ut-help"><summary>What the document covers</summary><p className="muted ut-pre">{plan.summary}</p></details>
      <div className="uat-tiles">
        {SECTIONS.map(([id, label]) => <button key={id} className={cx('uat-tile', section === id && 'ut-tile-on')} aria-pressed={section === id}
          onClick={() => { setSection(id); setModule(''); setEditing(null) }}>
          <b>{plan.counts[id].total}</b><span>{label}</span><small className="muted">{plan.counts[id].open} to review</small></button>)}
      </div>
      {!plan.has_site_map && <div className="ut-actions"><small className="muted">Map the website to see which screen each item belongs to.</small>
        <button className="secondary-btn" onClick={() => onTab('map')}>Open Site map</button></div>}
    </section>
    {choosing && chooser}

    {plan.document_roles.length > 0 && <RoleMatch key={`${plan.source_id}-${plan.roles_confirmed}-${rolesOpen}`} plan={plan} setup={setup} busy={busy}
      open={!plan.roles_confirmed || rolesOpen} onOpen={() => setRolesOpen(true)} onRoles={() => onTab('roles')}
      onConfirm={async roles => { if (await act(() => send(`${base}/plan/roles`, 'PUT', { roles }), 'Roles confirmed.')) setRolesOpen(false) }} />}

    <p className="muted">{SECTIONS.find(s => s[0] === section)![2]}</p>
    <div className="uat-filters">
      <input type="search" aria-label="Search the test plan" placeholder="Search" value={search} onChange={e => setSearch(e.target.value)} />
      <select aria-label="Plan module" value={module} onChange={e => setModule(e.target.value)}><option value="">All modules</option>{modules.map(m => <option key={m}>{m}</option>)}</select>
      <select aria-label="Plan status" value={status} onChange={e => setStatus(e.target.value)}><option value="">Any status</option>
        {(Object.keys(STATUS) as Status[]).map(s => <option key={s} value={s}>{STATUS[s][0]}</option>)}</select>
      <button className="secondary-btn" disabled={busy} onClick={() => setEditing({ value: { ...blank, module } })}><Plus size={14} />Add item</button>
      {waiting.length > 0 && <button className="approve-btn" disabled={busy} onClick={() => { if (window.confirm(`Accept ${waiting.length} items?`)) void review(waiting.map(i => i.id), 'accepted') }}>Accept {waiting.length} shown</button>}
    </div>
    {editing && !editing.id && <ItemEditor section={section} initial={editing.value} busy={busy} onSave={v => void save(v)} onCancel={() => setEditing(null)} />}
    {filtered.length === 0 && <div className="empty-box">{inSection.length ? 'Nothing matches these filters.' : 'Nothing was found for this part. Add an item if the document has one.'}</div>}
    <ul className="findings-list">{filtered.slice(0, shown).map(i => {
      const roles = roleOf(i.who)
      return <li key={i.id} className={cx('nb-card findings-item uat-check', i.status === 'rejected' && 'ut-rejected')}>
        <button className="uat-check-head" aria-expanded={open === i.id} onClick={() => { setOpen(open === i.id ? '' : i.id); setEditing(null) }}>
          <span className="findings-meta">
            <span className={`status-badge ${STATUS[i.status][1]}`}>{STATUS[i.status][0]}</span>
            <small className="muted">{[i.id, i.module, i.kind, i.edited ? 'Edited' : ''].filter(Boolean).join(' · ')}</small>
          </span>
          <span className="uat-check-title"><b className="findings-title">{i.title}</b><small>{open === i.id ? 'Hide' : 'Details'}</small></span>
        </button>
        <div className="ut-facts">
          {i.who && <span><b>Who:</b> {i.who}{roles.length ? ` → ${roles.join(', ')}` : ''}</span>}
          {i.expected && <span><b>Expected:</b> {i.expected}</span>}
          {i.needs.length > 0 && <span><b>Needs first:</b> {i.needs.join(', ')}</span>}
          {i.affects.length > 0 && <span><b>Affects:</b> {i.affects.join(', ')}</span>}
          {i.matches[0] && <span><b>Screen:</b> {i.matches[0].title} ({i.matches[0].path})</span>}
          {plan.has_site_map && (i.section === 'tests' || i.section === 'rules') && !i.matches.length && <span className="ut-problem">No matching screen found</span>}
          {i.answer && <span><b>Answer:</b> {i.answer}</span>}
        </div>
        {open === i.id && (editing?.id === i.id
          ? <ItemEditor section={i.section} initial={editing.value} busy={busy} onSave={v => void save(v)} onCancel={() => setEditing(null)} />
          : <div className="uat-check-body">
            {i.detail && i.detail !== i.title && <p className="findings-detail ut-pre">{i.detail}</p>}
            {i.where && <p className="findings-detail"><b>Where in the menu:</b> {i.where}</p>}
            {i.how_to_test && <div><b className="uat-label">How to test</b><p className="findings-detail ut-pre">{i.how_to_test}</p></div>}
            <div><b className="uat-label">From the document{i.source_place ? ` · ${i.source_place}` : ''}</b>
              {i.source_line && <p className="ut-source">{i.source_line}</p>}</div>
            {plan.has_site_map && (i.section === 'tests' || i.section === 'rules') && <ScreenMatch item={i} busy={busy}
              onPick={screen => void act(() => send(`${base}/plan/items/${i.id}`, 'PUT', { ...toInput(i), screen }))} />}
            <div className="ut-actions">
              {i.status !== 'accepted' && <button className="approve-btn" disabled={busy} onClick={() => void review([i.id], 'accepted')}>Accept</button>}
              {i.status !== 'rejected' && <button className="reject-btn" disabled={busy} onClick={() => void review([i.id], 'rejected')}>Reject</button>}
              {i.status !== 'open' && <button className="secondary-btn" disabled={busy} onClick={() => void review([i.id], 'open')}>Back to review</button>}
              <button className="secondary-btn" disabled={busy} onClick={() => setEditing({ id: i.id, value: toInput(i) })}>Edit</button>
            </div>
          </div>)}
      </li>
    })}</ul>
    {shown < filtered.length && <div><button className="secondary-btn" onClick={() => setShown(n => n + PAGE)}>Show more ({filtered.length - shown} left)</button></div>}
  </>
}

function ScreenMatch({ item, busy, onPick }: { item: Item; busy: boolean; onPick: (screen: string | null) => void }) {
  const [custom, setCustom] = useState(item.screen || '')
  return <div className="ut-copy">
    <b className="uat-label">Matching screens on the website</b>
    {item.matches.length === 0 && <small className="muted">{item.screen === '' ? 'You marked this as having no screen.' : 'PIOS found no screen with a similar name.'}</small>}
    {item.matches.map(m => <div key={m.path} className="ut-actions">
      <span className="findings-detail">{m.title} · {m.path}{m.roles.length ? ` · seen by ${m.roles.join(', ')}` : ''}</span>
      {item.screen !== m.path && <button className="uat-cell" disabled={busy} onClick={() => onPick(m.path)}>Use this screen</button>}
    </div>)}
    <div className="ut-actions">
      <input aria-label="Screen address" placeholder="/orders" value={custom} onChange={e => setCustom(e.target.value)} />
      <button className="secondary-btn" disabled={busy || !custom.trim().startsWith('/')} onClick={() => onPick(custom.trim())}>Set screen</button>
      {item.screen !== '' && <button className="secondary-btn" disabled={busy} onClick={() => onPick('')}>No screen</button>}
      {item.screen !== null && <button className="secondary-btn" disabled={busy} onClick={() => onPick(null)}>Match automatically</button>}
    </div>
  </div>
}

function RoleMatch({ plan, setup, busy, open, onOpen, onRoles, onConfirm }: {
  plan: Plan; setup: Setup; busy: boolean; open: boolean; onOpen: () => void; onRoles: () => void; onConfirm: (r: Record<string, string>) => void
}) {
  const [map, setMap] = useState<Record<string, string>>(() => Object.fromEntries(plan.document_roles.map(r => [r.name, r.role])))
  const matched = plan.document_roles.filter(r => r.role).length
  if (!open) return <div className="ut-actions"><small className="muted">Roles confirmed: {matched} of {plan.document_roles.length} document roles are linked to a login role.</small>
    <button className="secondary-btn" onClick={onOpen}>Change roles</button></div>
  return <section className="nb-card ut-form" aria-label="Match document roles">
    <h3>Match the document's roles to your login roles</h3>
    <p className="muted">Confirm this once. Leave a role empty if nobody signs in as it.</p>
    {setup.roles.length === 0 ? <div className="ut-actions"><span className="ut-problem">No login roles are set up yet.</span>
      <button className="secondary-btn" onClick={onRoles}>Set up roles</button></div> : <>
      <div className="ut-grid ut-scroll">{plan.document_roles.map(r => <label key={r.name} className="field">
        <span>{r.name} <small className="muted">({r.count})</small></span>
        <select value={map[r.name] || ''} onChange={e => setMap({ ...map, [r.name]: e.target.value })}>
          <option value="">No login role</option>{setup.roles.map(s => <option key={s.name}>{s.name}</option>)}</select></label>)}</div>
      <div className="ut-actions"><button className="primary-btn" disabled={busy} onClick={() => onConfirm(map)}>Confirm roles</button></div>
    </>}
  </section>
}

function ItemEditor({ section, initial, busy, onSave, onCancel }: { section: Section; initial: ItemInput; busy: boolean; onSave: (v: ItemInput) => void; onCancel: () => void }) {
  const [v, setV] = useState(initial)
  const [needs, setNeeds] = useState(initial.needs.join(', '))
  const [affects, setAffects] = useState(initial.affects.join(', '))
  const set = (k: keyof ItemInput) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value })
  const list = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean)
  const field = (k: keyof ItemInput, label: string, max: number) => <label className="field"><span>{label}</span><input maxLength={max} value={v[k] as string} onChange={set(k)} /></label>
  const area = (k: keyof ItemInput, label: string, max: number) => <label className="field ut-wide"><span>{label}</span><textarea rows={3} maxLength={max} value={v[k] as string} onChange={set(k)} /></label>
  return <form className="nb-card ut-form" aria-label="Edit plan item" onSubmit={e => { e.preventDefault(); onSave({ ...v, needs: list(needs), affects: list(affects) }) }}>
    <div className="ut-grid">
      <label className="field ut-wide"><span>Title</span><input required maxLength={300} value={v.title} onChange={set('title')} /></label>
      {field('module', 'Module', 120)}
      {field('kind', 'Type', 60)}
      {(section === 'tests' || section === 'rules') && <>{field('who', 'Who does it', 300)}{field('where', 'Where in the menu', 300)}</>}
      {section === 'dependencies' && <>
        <label className="field"><span>Needs first (comma separated)</span><input value={needs} onChange={e => setNeeds(e.target.value)} /></label>
        <label className="field"><span>Affects (comma separated)</span><input value={affects} onChange={e => setAffects(e.target.value)} /></label>
      </>}
      {area('detail', 'Description', 4000)}
      {section === 'tests' && area('expected', 'Expected outcome', 2000)}
      {area('how_to_test', 'How to test', 4000)}
      {section === 'questions' && area('answer', 'Answer', 2000)}
    </div>
    <div className="ut-actions"><button className="primary-btn" disabled={busy}>Save</button><button type="button" className="secondary-btn" onClick={onCancel}>Cancel</button></div>
  </form>
}
