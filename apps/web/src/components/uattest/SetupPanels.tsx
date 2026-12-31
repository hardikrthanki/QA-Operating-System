import { useEffect, useRef, useState } from 'react'
import { request } from '../../lib/api'
import type { Environment } from '../../lib/types'
import { message, ROLE_KINDS, send, upload } from './types'
import type { RoleKind, RoundDetail, RoundSettings, Setup, TestRole } from './types'

type Notify = (text: string, kind?: 'success' | 'error') => void

export function RolesPanel({ base, setup, notify, onChange, onOpenSetup }: {
  base: string; setup: Setup; notify: Notify; onChange: () => Promise<void>; onOpenSetup: () => void
}) {
  const [roles, setRoles] = useState<TestRole[]>(setup.roles)
  const [busy, setBusy] = useState(false)
  const [demo, setDemo] = useState(setup.demo_sign_in_button || '')
  const picker = useRef<HTMLInputElement>(null)
  const savedRoles = JSON.stringify(setup.roles)
  useEffect(() => setRoles(JSON.parse(savedRoles)), [savedRoles])
  const patch = (i: number, next: Partial<TestRole>) => setRoles(list => list.map((r, j) => j === i ? { ...r, ...next } : r))

  async function save() {
    setBusy(true)
    try {
      await send(`${base}/roles`, 'PUT', { roles })
      notify('Roles saved.')
      await onChange()
    } catch (err) { notify(message(err, 'Could not save roles'), 'error') } finally { setBusy(false) }
  }
  async function saveDemo() {
    const path = base.replace(/\/uat-testing$/, '/test-profile')
    setBusy(true)
    try {
      const profile = await request<Record<string, unknown>>(path)
      await send(path, 'PUT', { ...profile, demo_sign_in_button: demo.trim() || null })
      notify('Demo sign-in button saved.')
      await onChange()
    } catch (err) { notify(message(err, 'Could not save the label'), 'error') } finally { setBusy(false) }
  }
  async function addFile(file: File) {
    try { await upload(`${base}/uploads`, file); notify(`Added ${file.name}.`); await onChange() }
    catch (err) { notify(message(err, 'Could not add the file'), 'error') }
  }

  return <>
    <section className="nb-card ut-form">
      <h3>Roles</h3>
      <p className="muted">Each role signs in one way. Changing a role returns the checks that use it to draft.</p>
      {roles.length === 0 && <div className="empty-box">No roles yet. Add the roles you want to test, such as Admin or Sales.</div>}
      {roles.map((role, i) => <div key={i} className="ut-role-row">
        <label className="field"><span>Role name</span><input maxLength={60} value={role.name} onChange={e => patch(i, { name: e.target.value })} /></label>
        <label className="field"><span>Signs in with</span><select value={role.kind} onChange={e => patch(i, { kind: e.target.value as RoleKind, account: '' })}>
          {(Object.keys(ROLE_KINDS) as RoleKind[]).map(k => <option key={k} value={k}>{ROLE_KINDS[k]}</option>)}</select></label>
        {role.kind === 'credential' && <label className="field"><span>Saved login</span><select value={role.account} onChange={e => patch(i, { account: e.target.value })}>
          <option value="">Choose</option>{setup.credentials.map(c => <option key={c}>{c}</option>)}</select></label>}
        {role.kind === 'demo' && <label className="field"><span>Text on the demo account</span><input maxLength={60} value={role.account} placeholder="Name or number shown" onChange={e => patch(i, { account: e.target.value })} /></label>}
        {role.kind === 'session' && <small className="muted">Uses the browser sign-in saved for the test website in Settings.</small>}
        {role.kind === 'none' && <span />}
        <button className="secondary-btn" onClick={() => setRoles(list => list.filter((_, j) => j !== i))}>Remove</button>
      </div>)}
      {roles.some(r => r.kind === 'demo') && <div className="ut-role-row">
        <label className="field"><span>Demo sign-in button label</span><input maxLength={80} placeholder="Sign in with a demo account" value={demo} onChange={e => setDemo(e.target.value)} /></label>
        <button className="secondary-btn" disabled={busy || demo.trim() === (setup.demo_sign_in_button || '')} onClick={() => void saveDemo()}>Save label</button>
      </div>}
      {roles.some(r => r.kind === 'demo') && !setup.demo_sign_in_button && <div className="warn-box">Enter the label of the button that opens the demo accounts on your sign-in screen.</div>}
      {roles.some(r => r.kind === 'credential') && setup.credentials.length === 0 && <div className="warn-box">No saved logins yet. <button className="uat-cell" onClick={onOpenSetup}>Add one in Settings</button></div>}
      <div className="ut-actions">
        <button className="secondary-btn" onClick={() => setRoles(list => [...list, { name: '', kind: setup.demo_sign_in_button ? 'demo' : 'credential', account: '' }])}>Add role</button>
        <button className="primary-btn" disabled={busy} onClick={() => void save()}>Save roles</button>
      </div>
    </section>
    <section className="nb-card ut-form">
      <h3>Files for upload steps</h3>
      <p className="muted">Checks can upload these files with <code>Upload file-name.csv</code>. CSV, PDF, PNG, JPG, XLSX and TXT up to 10 MB.</p>
      {setup.uploads.length ? <ul className="uat-lines">{setup.uploads.map(f => <li key={f}><code>{f}</code></li>)}</ul> : <p className="muted">No files yet.</p>}
      <input ref={picker} type="file" hidden accept=".csv,.pdf,.png,.jpg,.jpeg,.xlsx,.txt" aria-label="Upload file for checks"
        onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void addFile(f) }} />
      <div><button className="secondary-btn" onClick={() => picker.current?.click()}>Add file</button></div>
    </section>
  </>
}

const LISTS: Array<[keyof RoundSettings, string]> = [
  ['questions', 'Questions'], ['improvements', 'Improvements across the application'], ['observations', 'General observations'],
  ['remaining', 'Still to test'], ['notes', 'Notes'],
]

export function SettingsPanel({ base, round, envs, notify, onChange, onDeleted }: {
  base: string; round: RoundDetail; envs: Environment[]; notify: Notify; onChange: () => Promise<void>; onDeleted: () => void
}) {
  const [title, setTitle] = useState(round.title)
  const [env, setEnv] = useState(round.environment_id || '')
  const [s, setS] = useState<RoundSettings>(round.settings)
  const [lists, setLists] = useState<Record<string, string>>(() => Object.fromEntries(LISTS.map(([k]) => [k, (round.settings[k] as string[]).join('\n')])))
  const [busy, setBusy] = useState(false)
  const num = (v: string) => v.trim() === '' ? null : Number(v)

  async function save() {
    setBusy(true)
    try {
      const settings = { ...s, ...Object.fromEntries(LISTS.map(([k]) => [k, lists[k].split('\n').map(l => l.trim()).filter(Boolean)])) }
      await send(base, 'PUT', { title, environment_id: env || null, settings })
      notify('Round settings saved.')
      await onChange()
    } catch (err) { notify(message(err, 'Could not save settings'), 'error') } finally { setBusy(false) }
  }
  async function remove() {
    if (!window.confirm(`Delete "${round.title}" and its checks? Results already published to UAT Results stay.`)) return
    try { await send(base, 'DELETE'); notify('Round deleted.'); onDeleted() }
    catch (err) { notify(message(err, 'Could not delete the round'), 'error') }
  }

  return <form className="nb-card ut-form" onSubmit={e => { e.preventDefault(); void save() }}>
    <h3>Round settings</h3>
    <div className="ut-grid">
      <label className="field"><span>Title</span><input required maxLength={200} value={title} onChange={e => setTitle(e.target.value)} /></label>
      <label className="field"><span>Test website</span><select value={env} onChange={e => setEnv(e.target.value)}>
        <option value="">Choose</option>{envs.map(x => <option key={x.id} value={x.id}>{x.name} · {x.base_url}</option>)}</select></label>
      <label className="field ut-wide"><span>Scope</span><textarea rows={2} maxLength={1000} value={s.scope} onChange={e => setS({ ...s, scope: e.target.value })} /></label>
      <label className="field ut-wide"><span>Summary for the report (optional)</span><textarea rows={3} maxLength={4000} value={s.summary} onChange={e => setS({ ...s, summary: e.target.value })} /></label>
      <label className="field"><span>Screen width</span><input type="number" min={320} max={2560} placeholder="1440" value={s.viewport_width ?? ''} onChange={e => setS({ ...s, viewport_width: num(e.target.value) })} /></label>
      <label className="field"><span>Screen height</span><input type="number" min={480} max={1600} placeholder="900" value={s.viewport_height ?? ''} onChange={e => setS({ ...s, viewport_height: num(e.target.value) })} /></label>
      <label className="field"><span>Simulated latitude</span><input type="number" step="any" min={-90} max={90} value={s.latitude ?? ''} onChange={e => setS({ ...s, latitude: num(e.target.value) })} /></label>
      <label className="field"><span>Simulated longitude</span><input type="number" step="any" min={-180} max={180} value={s.longitude ?? ''} onChange={e => setS({ ...s, longitude: num(e.target.value) })} /></label>
      {LISTS.map(([k, label]) => <label key={k} className="field ut-wide"><span>{label} (one per line)</span>
        <textarea rows={2} value={lists[k]} onChange={e => setLists({ ...lists, [k]: e.target.value })} /></label>)}
    </div>
    <div className="ut-actions">
      <button className="primary-btn" disabled={busy || round.status === 'running'}>Save settings</button>
      <button type="button" className="reject-btn" disabled={round.status === 'running'} onClick={() => void remove()}>Delete round</button>
    </div>
  </form>
}
