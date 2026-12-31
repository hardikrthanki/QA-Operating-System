import { useCallback, useEffect, useMemo, useState } from 'react'
import { request } from '../../lib/api'
import { message, send } from './types'

type Rule = '' | 'allowed' | 'denied'
type Cell = { seen: boolean | null; says: Rule; rule: Rule; check?: { result: 'pass' | 'fail' | 'review' | 'waiting' | 'blocked'; ref: string; check_id: string } }
type Row = { key: string; kind: 'screen' | 'action'; label: string; screen: string; path: string; module: string; source: string; roles: Record<string, Cell> }
type Access = { roles: string[]; rows: Row[] }

const RESULT: Record<string, [string, string]> = {
  pass: ['Passed', 'success'], fail: ['Failed', 'danger'], review: ['Needs review', 'warning'], waiting: ['Not run', 'muted'], blocked: ['Blocked', 'warning'],
}
const best = (c: Cell): Rule => c.says || (c.seen === true ? 'allowed' : c.seen === false ? 'denied' : '')
// The site does something other than what the document or the confirmed rule says.
const differs = (c: Cell, rule: Rule) => c.seen !== null && (rule || c.says) !== '' && (rule || c.says) !== (c.seen ? 'allowed' : 'denied')
const needsLook = (c: Cell, rule: Rule) => differs(c, rule) || c.check?.result === 'fail' || c.check?.result === 'review'

export function AccessPanel({ base, running, notify, onOpenCheck, onCreate, onMap, onChange }: {
  base: string; running: boolean; notify: (t: string, k?: 'success' | 'error') => void
  onOpenCheck: (id: string, done: boolean) => void; onCreate: () => void; onMap: () => void; onChange: () => Promise<unknown>
}) {
  const [data, setData] = useState<Access | null>(null)
  const [edits, setEdits] = useState<Record<string, Record<string, Rule>>>({})
  const [show, setShow] = useState('')
  const [open, setOpen] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const load = useCallback(async () => setData(await request<Access>(`${base}/access`)), [base])
  useEffect(() => { load().catch(err => { setData({ roles: [], rows: [] }); notify(message(err, 'Could not load role access'), 'error') }) }, [load, running])

  const ruleOf = (row: Row, role: string): Rule => edits[row.key]?.[role] ?? row.roles[role].rule
  const cells = useMemo(() => (data?.rows || []).flatMap(row => data!.roles.map(role => ({ row, role }))), [data])
  const undecided = cells.filter(({ row, role }) => !ruleOf(row, role)).length
  const conflicts = cells.filter(({ row, role }) => needsLook(row.roles[role], ruleOf(row, role))).length
  const groups = useMemo(() => {
    const out = new Map<string, Row[]>()
    for (const row of data?.rows || []) {
      if (show === 'open' && !data!.roles.some(r => !ruleOf(row, r))) continue
      if (show === 'differs' && !data!.roles.some(r => needsLook(row.roles[r], ruleOf(row, r)))) continue
      out.set(row.module, [...(out.get(row.module) || []), row])
    }
    return Array.from(out.entries())
  }, [data, show, edits])

  if (!data) return <p className="muted">Loading role access…</p>
  if (!data.rows.length) return <div className="empty-box"><div>Map the website first. PIOS then lists every screen and action here, with what each role was able to see.</div>
    <button className="secondary-btn" onClick={onMap}>Open Site map</button></div>

  const set = (row: Row, role: string, rule: Rule) => setEdits(prev => ({ ...prev, [row.key]: { ...prev[row.key], [role]: rule } }))
  function fill() {
    const next = { ...edits }
    for (const { row, role } of cells) {
      const value = best(row.roles[role])
      if (!ruleOf(row, role) && value) next[row.key] = { ...next[row.key], [role]: value }
    }
    setEdits(next)
  }
  async function save() {
    setBusy(true)
    try { setData(await send<Access>(`${base}/access`, 'PUT', { rules: edits })); setEdits({}); notify('Access rules saved.'); onChange().catch(() => undefined) }
    catch (err) { notify(message(err, 'Could not save the access rules'), 'error') } finally { setBusy(false) }
  }
  const changed = Object.keys(edits).length > 0
  const decided = cells.some(({ row, role }) => row.roles[role].rule)
  const expand = Boolean(show) || groups.length === 1

  return <>
    <section className="nb-card ut-form">
      <h3>What each role should be able to do</h3>
      <p className="muted">PIOS shows what each role could see while mapping, and what your document says. You decide what is right. The access checks then test your decision.</p>
      <div className="ut-chips"><span className="ut-chip">{undecided} not decided</span><span className="ut-chip">{conflicts} where the website differs or a check failed</span></div>
      <div className="ut-actions">
        <button className="primary-btn" disabled={busy || running || !changed} onClick={() => void save()}>{busy ? 'Saving…' : 'Save rules'}</button>
        {undecided > 0 && <button className="secondary-btn" disabled={running} onClick={fill}>Fill undecided from the document and site map</button>}
        {changed ? <><button className="secondary-btn" onClick={() => setEdits({})}>Undo</button><small className="ut-problem">Look through the choices, then save.</small></>
          : decided && <button className="secondary-btn" disabled={running} onClick={onCreate}>Create access checks</button>}
        <select aria-label="Show" value={show} onChange={e => setShow(e.target.value)}><option value="">Everything</option><option value="open">Not decided</option><option value="differs">Differs or failed</option></select>
      </div>
    </section>
    {groups.length === 0 && <div className="empty-box">Nothing matches this choice.</div>}
    {groups.map(([module, rows]) => {
      const isOpen = expand || open.has(module)
      const left = rows.reduce((n, row) => n + data.roles.filter(r => !ruleOf(row, r)).length, 0)
      return <section key={module} className="nb-card ut-form">
        <button className="uat-check-head" aria-expanded={isOpen} disabled={expand} onClick={() => setOpen(prev => { const next = new Set(prev); if (next.has(module)) next.delete(module); else next.add(module); return next })}>
          <span className="uat-check-title"><b className="findings-title">{module}</b><small>{rows.length} item{rows.length === 1 ? '' : 's'}{left ? ` · ${left} not decided` : ''}</small></span></button>
        {isOpen && <div className="uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Screen or action</th>{data.roles.map(r => <th key={r}>{r}</th>)}</tr></thead>
          <tbody>{rows.map(row => <tr key={row.key}><td>{row.kind === 'screen' ? <b>{row.label}</b> : <>{row.label}<br /><small className="muted">on {row.screen}</small></>}</td>
            {data.roles.map(role => {
              const cell = row.roles[role], rule = ruleOf(row, role)
              return <td key={role}><div className="ut-copy">
                <select aria-label={`${row.label} for ${role}`} disabled={running} value={rule} onChange={e => set(row, role, e.target.value as Rule)}>
                  <option value="">Not decided</option><option value="allowed">Allowed</option><option value="denied">Not allowed</option></select>
                <small className={differs(cell, rule) ? 'ut-problem' : 'muted'}>{cell.seen === null ? 'Not mapped' : cell.seen ? 'Seen by this role' : 'Not seen by this role'}{cell.says ? `. ${row.source} says ${cell.says === 'allowed' ? 'allowed' : 'not allowed'}` : ''}</small>
                {cell.check && <button className="uat-cell" onClick={() => onOpenCheck(cell.check!.check_id, cell.check!.result !== 'waiting')}>{cell.check.ref} <span className={`status-badge ${RESULT[cell.check.result][1]}`}>{RESULT[cell.check.result][0]}</span></button>}
              </div></td>
            })}</tr>)}</tbody></table></div>}
      </section>
    })}
  </>
}
