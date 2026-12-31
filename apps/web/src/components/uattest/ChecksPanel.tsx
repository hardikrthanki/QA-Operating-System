import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, Plus } from 'lucide-react'
import { RESULT_LABELS, RESULT_TONES } from '../uat/types'
import type { UatResult } from '../uat/types'
import { Menu } from './steps'
import type { Check } from './types'

export type Filter = { module: string; role: string; state: string; search: string }
export const NO_FILTER: Filter = { module: '', role: '', state: '', search: '' }
export const RESULTS: UatResult[] = ['pass', 'fail', 'improve', 'info', 'blocked']
const PAGE = 50

export function ResultBadge({ check }: { check: Check }) {
  if (check.run_status === 'running') return <span className="status-badge muted">Running</span>
  if (check.run_status !== 'done') return <span className="status-badge muted">Not run</span>
  const r = check.review.result
  return r ? <span className={`status-badge ${RESULT_TONES[r]}`}>{RESULT_LABELS[r]}</span> : <span className="status-badge warning">Needs review</span>
}

const isDraft = (c: Check) => c.approval_status === 'draft'
const ready = (list: Check[]) => list.filter(c => isDraft(c) && !c.approval_problem)

function matches(c: Check, f: Filter) {
  if (f.module && c.definition.module !== f.module) return false
  if (f.role && c.definition.role !== f.role) return false
  if (f.state === 'draft' && !isDraft(c)) return false
  if (f.state === 'approved' && isDraft(c)) return false
  if (f.state === 'problem' && !c.approval_problem) return false
  if (f.state === 'not_run' && c.run_status !== 'not_run') return false
  if (f.state === 'review' && (c.run_status !== 'done' || c.review.result)) return false
  if (RESULTS.includes(f.state as UatResult) && (c.run_status !== 'done' || c.review.result !== f.state)) return false
  const needle = f.search.trim().toLowerCase()
  return !needle || `${c.ref} ${c.definition.title} ${c.definition.expected}`.toLowerCase().includes(needle)
}

export type CheckActions = {
  build: () => void; write: () => void; copyFrom: () => void; importFile: () => void; exportFile: () => void
  approve: (list: Check[]) => void; run: (ids: string[]) => void; unapprove: (ids: string[]) => void
  edit: (c: Check) => void; duplicate: (c: Check) => void; copyRoles: (c: Check) => void; remove: (c: Check) => void; result: (c: Check) => void
}

export function ChecksPanel({ checks, filter, setFilter, picked, setPicked, open, setOpen, running, busy, manyRoles, on }: {
  checks: Check[]; filter: Filter; setFilter: (f: Filter) => void; picked: Set<string>; setPicked: (s: Set<string>) => void
  open: string; setOpen: (id: string) => void; running: boolean; busy: boolean; manyRoles: boolean; on: CheckActions
}) {
  // What a person opened or closed. Groups they have not touched follow the default.
  const [groupsOpen, setGroupsOpen] = useState<Record<string, boolean>>({})
  const [shown, setShown] = useState<Record<string, number>>({})
  const modules = useMemo(() => Array.from(new Set(checks.map(c => c.definition.module))), [checks])
  const roles = useMemo(() => Array.from(new Set(checks.map(c => c.definition.role).filter(Boolean))), [checks])
  const filtered = useMemo(() => checks.filter(c => matches(c, filter)), [checks, filter])
  const groups = useMemo(() => {
    const out = new Map<string, Check[]>()
    for (const c of filtered) out.set(c.definition.module, [...(out.get(c.definition.module) || []), c])
    return Array.from(out.entries())
  }, [filtered])
  const first = useRef(true)
  useEffect(() => { if (first.current) first.current = false; else { setGroupsOpen({}); setShown({}) } }, [filter])
  const openByDefault = groups.length === 1 || filtered.length <= 20

  const selected = checks.filter(c => picked.has(c.id))
  const approved = selected.filter(c => !isDraft(c)).map(c => c.id)
  const drafts = filtered.filter(isDraft)
  const filtering = Boolean(filter.module || filter.role || filter.state || filter.search.trim())
  const set = (part: Partial<Filter>) => setFilter({ ...filter, ...part })
  const pick = (ids: string[], add: boolean) => { const next = new Set(picked); ids.forEach(id => add ? next.add(id) : next.delete(id)); setPicked(next) }

  return <>
    <div className="ut-actions">
      <Menu label={<><Plus size={15} />Add checks</>} className="primary-btn" disabled={running} items={[
        { label: 'Create checks for me', hint: 'From the site map, your document and the access rules', onPick: on.build },
        { label: 'Write my own', hint: 'Start empty or from a template', onPick: on.write },
        { label: 'Copy from a flow or test case', onPick: on.copyFrom },
        { label: 'Import a file', hint: 'A checks file exported from PIOS', disabled: busy, onPick: on.importFile },
      ]} />
      {!selected.length && ready(drafts).length > 0 && <button className="approve-btn" disabled={running} onClick={() => on.approve(drafts)}>Approve {ready(drafts).length} {filtering ? 'shown' : 'drafts'}</button>}
      {checks.length > 0 && <Menu label="More" items={[
        { label: `Select all ${filtering ? 'shown' : 'checks'}`, disabled: !filtered.length, onPick: () => setPicked(new Set(filtered.map(c => c.id))) },
        { label: 'Export checks', hint: 'Save every check as a file', onPick: on.exportFile },
      ]} />}
    </div>

    {checks.length === 0 ? <div className="empty-box"><div>No checks yet. Let PIOS create them, or write your own.</div></div> : <>
      <div className="uat-filters">
        <input type="search" aria-label="Search checks" placeholder="Search checks" value={filter.search} onChange={e => set({ search: e.target.value })} />
        {modules.length > 1 && <select aria-label="Module" value={filter.module} onChange={e => set({ module: e.target.value })}><option value="">All modules</option>{modules.map(m => <option key={m}>{m}</option>)}</select>}
        {roles.length > 1 && <select aria-label="Role" value={filter.role} onChange={e => set({ role: e.target.value })}><option value="">All roles</option>{roles.map(r => <option key={r}>{r}</option>)}</select>}
        <select aria-label="Status" value={filter.state} onChange={e => set({ state: e.target.value })}>
          <option value="">Any status</option><option value="draft">Draft</option><option value="problem">Needs your input</option><option value="approved">Approved</option>
          <option value="not_run">Not run</option><option value="review">Needs review</option>
          {RESULTS.map(r => <option key={r} value={r}>{RESULT_LABELS[r]}</option>)}</select>
        {filtering && <button className="secondary-btn" onClick={() => setFilter(NO_FILTER)}>Clear filters</button>}
      </div>

      {selected.length > 0 && <div className="ut-selection" role="status"><b>{selected.length} selected</b>
        {ready(selected).length > 0 && <button className="approve-btn" disabled={running} onClick={() => on.approve(selected.filter(isDraft))}>Approve {ready(selected).length}</button>}
        {approved.length > 0 && <>
          <button className="secondary-btn" disabled={running || busy} onClick={() => on.run(approved)}>Run {approved.length}</button>
          <button className="secondary-btn" disabled={running || busy} onClick={() => on.unapprove(approved)}>Return to draft</button></>}
        <button className="secondary-btn" onClick={() => setPicked(new Set())}>Clear selection</button></div>}

      {filtering && <p className="muted uat-count">{filtered.length} of {checks.length} checks match</p>}
      {filtered.length === 0 && <div className="empty-box">No checks match these filters.</div>}
      {groups.map(([name, list]) => {
        const isOpen = groupsOpen[name] ?? openByDefault
        const can = ready(list).length, stuck = list.filter(c => c.approval_problem).length
        const review = list.filter(c => c.run_status === 'done' && !c.review.result).length
        const facts = [`${list.length} check${list.length === 1 ? '' : 's'}`, can && `${can} to approve`, stuck && `${stuck} need${stuck === 1 ? 's' : ''} your input`, review && `${review} to review`,
          ...RESULTS.map(r => { const n = list.filter(c => c.run_status === 'done' && c.review.result === r).length; return n ? `${n} ${RESULT_LABELS[r].toLowerCase()}` : '' })]
        const limit = shown[name] || PAGE
        return <section key={name} className="nb-card ut-group">
          <div className="ut-group-head">
            <input type="checkbox" aria-label={`Select all in ${name}`} checked={list.every(c => picked.has(c.id))} onChange={e => pick(list.map(c => c.id), e.target.checked)} />
            <button className="ut-group-name" aria-expanded={isOpen} onClick={() => setGroupsOpen({ ...groupsOpen, [name]: !isOpen })}>
              <ChevronRight size={16} /><b>{name}</b><small>{facts.filter(Boolean).join(' · ')}</small></button>
            {can > 0 && !selected.length && <button className="secondary-btn" disabled={running} aria-label={`Approve ${can} in ${name}`} onClick={() => on.approve(list.filter(isDraft))}>Approve {can}</button>}
          </div>
          {isOpen && <ul className="ut-group-list">{list.slice(0, limit).map(c => <li key={c.id} id={`check-${c.id}`}>
            <div className="ut-row">
              <input type="checkbox" aria-label={`Select ${c.ref}`} checked={picked.has(c.id)} onChange={e => pick([c.id], e.target.checked)} />
              <button className="ut-check-head" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? '' : c.id)}>
                <span><b>{c.definition.title}</b><small>{[c.ref, c.definition.role, c.definition.type, c.definition.writes_data ? 'Saves data' : ''].filter(Boolean).join(' · ')}</small></span>
                <span className="ut-badges">{isDraft(c) && <span className="status-badge muted">Draft</span>}
                  {c.run_status !== 'not_run' ? <ResultBadge check={c} /> : !isDraft(c) && <span className="status-badge success">Approved</span>}</span>
              </button>
            </div>
            {c.approval_problem && <small className="ut-problem">{c.approval_problem}</small>}
            {open === c.id && <div className="uat-check-body">
              {c.definition.expected && <p className="findings-detail"><b>Expected:</b> {c.definition.expected}</p>}
              <pre className="ut-log">{c.definition.steps}</pre>
              {c.definition.depends_on && <small className="muted">Runs only if {c.definition.depends_on} passed.</small>}
              {c.definition.workflow_module && <small className="muted">Covers {c.definition.workflow_module} step {c.definition.workflow_step}.</small>}
              <div className="ut-actions">
                {isDraft(c) && !c.approval_problem && <button className="approve-btn" disabled={running} onClick={() => on.approve([c])}>Approve</button>}
                {!isDraft(c) && <button className="secondary-btn" disabled={running || busy} onClick={() => on.run([c.id])}>{c.run_status === 'done' ? 'Run again' : 'Run'}</button>}
                {c.run_status === 'done' && <button className="secondary-btn" onClick={() => on.result(c)}>See result</button>}
                <button className="secondary-btn" disabled={running} onClick={() => on.edit(c)}>Edit</button>
                <Menu label="More" disabled={running} items={[
                  { label: 'Duplicate', onPick: () => on.duplicate(c) },
                  ...(manyRoles ? [{ label: 'Copy to other roles', onPick: () => on.copyRoles(c) }] : []),
                  { label: 'Delete', disabled: busy, onPick: () => on.remove(c) },
                ]} />
              </div>
            </div>}
          </li>)}</ul>}
          {isOpen && list.length > limit && <div><button className="secondary-btn" onClick={() => setShown({ ...shown, [name]: limit + PAGE })}>Show more of {list.length - limit} left</button></div>}
        </section>
      })}
    </>}
  </>
}
