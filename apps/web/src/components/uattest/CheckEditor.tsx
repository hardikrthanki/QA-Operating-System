import { useState } from 'react'
import type { Check, CheckInput, RoundDetail, Setup, WriteException } from './types'

const HELP: Array<[string, string]> = [
  ['Open /orders as Orders', 'Open a page'],
  ['Continue as Next part', 'Carry on from the same screen'],
  ['Click Save', 'Click a button or link'],
  ['Click exactly Save', 'Match the whole name'],
  ['Click #2 Edit', 'Use the second match'],
  ['Optionally Click Not now', 'Skip if it is not there'],
  ['Fill Name = {{record_name}}', 'Type into a field'],
  ['Fill #2 Phone = 99999', 'Fill the second matching field'],
  ['Select Status = Active', 'Choose from a standard list'],
  ['Pick Dealer = Nashik searching Nash', 'Choose from a custom or searchable dropdown'],
  ['Row {{record_name}} -> Edit', 'Act on one table row'],
  ['Confirm Yes', 'Confirm a dialog'],
  ['Upload stock.csv', 'Upload a file from the upload list'],
  ['Upload photo.png with Choose file', 'Upload through a button'],
  ['Download Export named .csv', 'Check that a file downloads'],
  ['Key Enter', 'Press a key'],
  ['Wait 1000', 'Wait in milliseconds'],
  ['Reload', 'Reload the page'],
  ['Screenshot Before saving', 'Take an extra screenshot'],
  ['Remember page as order_page', 'Save this page address'],
  ['Open ${order_page}', 'Open a saved page'],
  ['Capture total after Total', 'Save a number from the screen'],
  ['Compare total equals 100', 'Compare a saved value'],
  ['Switch to Manager', 'Change role for the next page'],
  ['Writes: creates an order', 'This step saves QA-TEST data'],
  ['Expect refusal', 'The app should refuse this save'],
  ['Expect Approved', 'Text must be shown'],
  ['Forbid Error', 'Text must not be shown'],
  ['Expect message Saved', 'A toast or validation message'],
  ['Expect button Approve', 'A control is available'],
  ['Expect no button Delete', 'A control is not available'],
  ['Expect disabled Save', 'A control is disabled'],
  ['Expect menu Orders, Dealers', 'Menu items are shown'],
  ['Expect every row Status is Active', 'Every table row matches'],
  ['Clear Name', 'Empty a field'],
  ['Pick Dealer = first option', 'Choose whatever is offered first'],
  ['Must be saved', 'The website accepted the save'],
  ['Must refuse Save', 'Click Save and check that nothing is saved'],
  ['Must save once with Save', 'Double-click Save and check that one record is made'],
  ['Must show 250 beside Total', 'A value is shown next to its label'],
  ['Must list {{record_name}} with Approved', 'The row for this record shows a value'],
  ['Must not list {{record_name}} with Approved', 'The row for this record does not show a value'],
  ['Must find no rows', 'The list is empty'],
  ['Must sort by Name', 'The column sorts the list'],
  ['Must change page', 'The next page shows other rows'],
  ['Must refuse access', 'This role cannot open the page'],
  ['Must load in 5 seconds', 'The page opens in time'],
  ['Must fit a phone', 'The page fits a phone screen'],
  ['Must have named controls', 'Screen readers can name every control'],
]

export function CheckEditor({ initial, setup, round, current, busy, onSave, onCancel }: {
  initial: CheckInput; setup: Setup; round: RoundDetail; current?: Check; busy: boolean
  onSave: (value: CheckInput) => void; onCancel: () => void
}) {
  const [value, setValue] = useState<CheckInput>(initial)
  const set = <K extends keyof CheckInput>(key: K, next: CheckInput[K]) => setValue(v => ({ ...v, [key]: next }))
  const modules = Array.from(new Set([...round.checks.map(c => c.definition.module), ...round.settings.coverage.map(s => s.module)]))
  const earlier = round.checks.filter(c => !current || c.position < current.position)
  const coverageAt = value.workflow_module ? round.settings.coverage.findIndex(s => s.module === value.workflow_module && s.step === value.workflow_step) : -1
  const setException = (index: number, patch: Partial<WriteException>) =>
    set('write_exceptions', value.write_exceptions.map((item, i) => i === index ? { ...item, ...patch } : item))

  return <form className="nb-card ut-form" onSubmit={event => { event.preventDefault(); onSave(value) }}>
    <h3>{current ? `Edit ${current.ref}` : 'New check'}</h3>
    {current?.approval_status === 'approved' && <p className="muted">Saving a change returns this check to draft and clears its result.</p>}
    {!current && <label className="field"><span>Start from a template</span>
      <select value="" onChange={event => {
        const t = setup.templates.find(item => item.id === event.target.value)
        if (t) setValue(v => ({ ...v, steps: t.steps, type: t.type, review: t.review }))
      }}>
        <option value="">Choose a template</option>
        {setup.templates.map(t => <option key={t.id} value={t.id}>{t.label}</option>)}
      </select></label>}
    <div className="ut-grid">
      <label className="field ut-wide"><span>Title</span><input required maxLength={300} value={value.title} onChange={e => set('title', e.target.value)} /></label>
      <label className="field"><span>Module</span><input required maxLength={120} list="ut-modules" value={value.module} onChange={e => set('module', e.target.value)} />
        <datalist id="ut-modules">{modules.map(m => <option key={m} value={m} />)}</datalist></label>
      <label className="field"><span>Role</span><select value={value.role} onChange={e => set('role', e.target.value)}>
        <option value="">No role</option>
        {value.role && !setup.roles.some(r => r.name === value.role) && <option value={value.role}>{value.role} (not set up)</option>}
        {setup.roles.map(r => <option key={r.name} value={r.name}>{r.name}</option>)}
      </select></label>
      <label className="field"><span>Type</span><select value={value.type} onChange={e => set('type', e.target.value)}>
        {Array.from(new Set([...setup.types, value.type])).map(t => <option key={t} value={t}>{t}</option>)}
      </select></label>
      <label className="field"><span>Runs only if this check passed</span><select value={value.depends_on} onChange={e => set('depends_on', e.target.value)}>
        <option value="">Nothing</option>
        {earlier.map(c => <option key={c.id} value={c.ref}>{c.ref} {c.definition.title}</option>)}
      </select></label>
      {round.settings.coverage.length > 0 && <label className="field ut-wide"><span>Workflow step covered</span>
        <select value={coverageAt < 0 ? '' : String(coverageAt)} onChange={e => {
          const picked = e.target.value === '' ? null : round.settings.coverage[Number(e.target.value)]
          const module = picked?.module || ''
          setValue(v => ({ ...v, workflow_module: module, workflow_step: picked?.step || '', module: v.module || module.slice(0, 120) }))
        }}>
          <option value="">None</option>
          {round.settings.coverage.map((s, i) => <option key={i} value={String(i)}>{s.module} · {s.step}. {s.action}</option>)}
        </select></label>}
      <label className="field ut-wide"><span>Expected result</span><textarea rows={2} maxLength={2000} value={value.expected} onChange={e => set('expected', e.target.value)} /></label>
      <label className="field ut-wide"><span>Steps</span><textarea className="ut-steps" required rows={10} maxLength={12000} spellCheck={false}
        placeholder={'Open /orders as Orders\nClick New order\nExpect Draft'} value={value.steps} onChange={e => set('steps', e.target.value)} /></label>
    </div>
    <details className="ut-help"><summary>Step commands</summary>
      <dl>{HELP.map(([cmd, what]) => <div key={cmd}><dt><code>{cmd}</code></dt><dd>{what}</dd></div>)}</dl>
      <p className="muted">{'{{record_name}}'} becomes this round's QA-TEST name, {'{{run}}'} a short code that is new on every run, and {'{{today+7}}'} a date. Use {'${name}'} to reuse a saved value.</p>
    </details>
    <label className="flow-toggle"><input type="checkbox" checked={value.review} onChange={e => set('review', e.target.checked)} />
      <span>I will always review this result myself</span></label>
    <details className="ut-help"><summary>Advanced data changes</summary>
      <label className="flow-toggle"><input type="checkbox" checked={value.linked_creates} onChange={e => set('linked_creates', e.target.checked)} />
        <span>Allow new records that refer only to records this round created</span></label>
      {value.write_exceptions.map((item, i) => <div key={i} className="ut-grid ut-exception">
        <label className="field"><span>Method</span><select value={item.method} onChange={e => setException(i, { method: e.target.value as WriteException['method'] })}>
          <option>POST</option><option>PUT</option><option>PATCH</option></select></label>
        <label className="field"><span>Exact request path</span><input required value={item.path} placeholder="/api/v1/attendance/check-in" onChange={e => setException(i, { path: e.target.value })} /></label>
        <label className="field"><span>Only for role</span><select required value={item.role} onChange={e => setException(i, { role: e.target.value })}>
          <option value="">Choose</option>{setup.roles.map(r => <option key={r.name}>{r.name}</option>)}</select></label>
        <label className="field"><span>Reason</span><input required minLength={5} value={item.reason} onChange={e => setException(i, { reason: e.target.value })} /></label>
        <div><button type="button" className="secondary-btn" onClick={() => set('write_exceptions', value.write_exceptions.filter((_, j) => j !== i))}>Remove exception</button></div>
      </div>)}
      {value.write_exceptions.length < 3 && <div><button type="button" className="secondary-btn" onClick={() => set('write_exceptions', [...value.write_exceptions, { method: 'POST', path: '', role: value.role, reason: '' }])}>
        Add a write exception</button></div>}
      <p className="muted">An exception lets this check send one request that has no QA-TEST name. It is shown again when you approve.</p>
    </details>
    <div className="ut-actions">
      <button className="primary-btn" disabled={busy}>{busy ? 'Saving…' : 'Save check'}</button>
      <button type="button" className="secondary-btn" onClick={onCancel}>Cancel</button>
    </div>
  </form>
}
