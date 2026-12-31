import { useEffect, useState } from 'react'
import { request } from '../../lib/api'
import { message } from './types'

type State = 'tested' | 'waiting' | 'none' | 'closed' | 'question'
type ModuleRow = {
  module: string; screens: number; screens_tested: number; screens_waiting: number; actions: number; actions_tested: number
  tabs: number; tabs_tested: number; fields: number; fields_tested: number; closed: number
}
type ScreenRow = {
  key: string; path: string; title: string; module: string; state: State; checks: string[]; actions: number; actions_tested: number
  fields: number; fields_tested: number; left: string[]
}
type PlanRow = { id: string; section: string; module: string; title: string; state: State; failed: boolean; checks: string[] }
type Coverage = {
  site: { modules: ModuleRow[]; screens: ScreenRow[]; not_reached: Array<{ role: string; where: string; what: string }> } | null
  plan: PlanRow[]; types: { types: string[]; modules: Array<{ module: string; cells: Record<string, [number, number]> }> }
}

const STATE: Record<State, [string, string]> = {
  tested: ['Tested', 'success'], waiting: ['Check not run yet', 'muted'], none: ['No check', 'warning'], closed: ['Did not open while mapping', 'danger'],
  question: ['Needs your answer', 'warning'],
}
const SECTION: Record<string, string> = { tests: 'What to test', rules: 'Business rule', dependencies: 'Dependency' }
const of = (done: number, all: number) => all ? `${done} of ${all}` : '—'

export function CoveragePanel({ base, stamp, notify, onSearch, onMap }: {
  base: string; stamp: string; notify: (t: string, k?: 'success' | 'error') => void; onSearch: (ref: string) => void; onMap: () => void
}) {
  const [data, setData] = useState<Coverage | null>(null)
  const [module, setModule] = useState('')
  const [left, setLeft] = useState(true)
  useEffect(() => {
    let live = true
    request<Coverage>(`${base}/site-coverage`).then(d => { if (live) setData(d) }).catch(err => notify(message(err, 'Could not load coverage'), 'error'))
    return () => { live = false }
  }, [base, stamp])
  if (!data) return <p className="muted">Loading coverage…</p>
  const { site, plan, types } = data
  const sum = (key: Exclude<keyof ModuleRow, 'module'>) => site?.modules.reduce((n, m) => n + m[key], 0) || 0
  const tested = plan.filter(p => p.state === 'tested').length
  const screens = (site?.screens || []).filter(s => (!module || s.module === module) && (!left || s.state !== 'tested' || s.left.length > 0))
  const items = plan.filter(p => !left || p.state !== 'tested')
  const refs = (list: string[]) => list.length ? <>{list.slice(0, 4).map(r => <button key={r} className="uat-cell" onClick={() => onSearch(r)}>{r}</button>)}{list.length > 4 ? ` +${list.length - 4}` : ''}</> : '—'

  return <>
    <div className="uat-tiles">
      {site && <>
        <div className="uat-tile"><b>{of(sum('screens_tested'), sum('screens'))}</b><span>Screens tested</span></div>
        <div className="uat-tile"><b>{of(sum('actions_tested') + sum('tabs_tested'), sum('actions') + sum('tabs'))}</b><span>Actions and tabs used</span></div>
        <div className="uat-tile"><b>{of(sum('fields_tested'), sum('fields'))}</b><span>Fields filled</span></div>
      </>}
      {plan.length > 0 && <div className="uat-tile"><b>{of(tested, plan.length)}</b><span>Document items tested</span></div>}
    </div>
    {!site && <div className="empty-box"><div>Map the website to see how much of it your checks cover.</div><button className="secondary-btn" onClick={onMap}>Open Site map</button></div>}
    {(site || plan.length > 0) && <label className="flow-toggle"><input type="checkbox" checked={left} onChange={e => setLeft(e.target.checked)} /><span>Show only what is left</span></label>}

    {site && <>
      <section className="nb-card ut-form"><h3>Website by module</h3>
        <div className="uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Module</th><th>Screens</th><th>Actions</th><th>Tabs</th><th>Fields</th><th>Did not open</th></tr></thead>
          <tbody>{site.modules.map(m => <tr key={m.module}><td><button className="uat-cell" aria-pressed={module === m.module} onClick={() => setModule(module === m.module ? '' : m.module)}>{m.module}</button></td>
            <td>{of(m.screens_tested, m.screens)}</td><td>{of(m.actions_tested, m.actions)}</td><td>{of(m.tabs_tested, m.tabs)}</td><td>{of(m.fields_tested, m.fields)}</td><td>{m.closed || '—'}</td></tr>)}</tbody></table></div></section>
      <details className="nb-card ut-help" open={Boolean(module)}><summary>Screens{module ? ` in ${module}` : ''} ({screens.length})</summary>
        {screens.length === 0 ? <p className="muted">Every screen and action here has been used by a check.</p> : <div className="uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Screen</th><th>Status</th><th>Checks</th><th>Not used yet</th></tr></thead>
          <tbody>{screens.slice(0, 300).map(s => <tr key={s.key}><td>{s.title}<br /><small className="muted">{s.path}</small></td>
            <td><span className={`status-badge ${STATE[s.state][1]}`}>{STATE[s.state][0]}</span></td><td>{refs(s.checks)}</td><td>{s.left.join(', ') || '—'}</td></tr>)}</tbody></table></div>}
      </details>
      {site.not_reached.length > 0 && <details className="nb-card ut-help"><summary>PIOS could not open these ({site.not_reached.length})</summary>
        <ul className="uat-lines ut-scroll">{site.not_reached.map((p, i) => <li key={i}><b>{p.where}</b> as {p.role}: {p.what}</li>)}</ul></details>}
    </>}

    {plan.length > 0 && <section className="nb-card ut-form"><h3>Your document</h3>
      {items.length === 0 ? <p className="muted">Every item has been tested.</p> : <div className="uat-table-wrap"><table className="uat-table">
        <thead><tr><th>Item</th><th>Module</th><th>Kind</th><th>Status</th><th>Checks</th></tr></thead>
        <tbody>{items.slice(0, 400).map(p => <tr key={p.id}><td>{p.id} {p.title}</td><td>{p.module}</td><td>{SECTION[p.section] || p.section}</td>
          <td><span className={`status-badge ${p.failed ? 'danger' : STATE[p.state][1]}`}>{p.failed ? 'Failed' : STATE[p.state][0]}</span></td><td>{refs(p.checks)}</td></tr>)}</tbody></table></div>}
    </section>}

    {types.modules.length > 0 && <details className="nb-card ut-help"><summary>Checks run by type</summary>
      <div className="uat-table-wrap"><table className="uat-table"><thead><tr><th>Module</th>{types.types.map(t => <th key={t}>{t}</th>)}</tr></thead>
        <tbody>{types.modules.map(m => <tr key={m.module}><td>{m.module}</td>{types.types.map(t => <td key={t}>{m.cells[t] ? of(m.cells[t][1], m.cells[t][0]) : '—'}</td>)}</tr>)}</tbody></table></div></details>}
  </>
}
