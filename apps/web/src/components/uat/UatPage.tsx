import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Upload } from 'lucide-react'
import { API, request } from '../../lib/api'
import type { Project } from '../../lib/types'
import { cx, severityLabel } from '../../lib/ui'
import type { Screen } from '../Shell'
import { bugLine, COVERAGE_LABELS, COVERAGE_TONES, openUatWith, RESULT_LABELS, RESULT_TONES, uatFilter } from './types'
import type { UatCase, UatCoverageState, UatDetail, UatResult, UatRound } from './types'
import { UatRoles } from './UatRoles'
import { UatOverallView, useUatOverall } from './UatOverall'

type Tab = 'checks' | 'roles' | 'modules' | 'coverage' | 'overall' | 'notes' | 'rounds'
const PAGE = 40
const RESULTS: UatResult[] = ['pass', 'fail', 'improve', 'info', 'blocked']
const DECIDED: Record<string, string> = { defect: 'Defect', improvement: 'Improvement', question: 'Question', not_issue: 'Not an issue' }

export function UatPage({ active, notify, onNavigate }: {
  active: Project | null
  notify: (text: string, kind?: 'success' | 'error') => void
  onNavigate: (screen: Screen) => void
}) {
  const projectId = active?.id || ''
  const [start] = useState(uatFilter)
  const [rounds, setRounds] = useState<UatRound[] | null>(null)
  const [roundId, setRoundId] = useState(start?.round || '')
  const [detail, setDetail] = useState<UatDetail | null>(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<Tab>(start?.overall ? 'overall' : start?.coverage ? 'coverage' : 'checks')
  const [module, setModule] = useState(start?.module || '')
  const [result, setResult] = useState<UatResult | ''>(start?.result || '')
  const [severity, setSeverity] = useState('')
  const [role, setRole] = useState(start?.role || '')
  const [moduleRole, setModuleRole] = useState('')
  const [search, setSearch] = useState('')
  const [shown, setShown] = useState(PAGE)
  const [coverState, setCoverState] = useState<UatCoverageState | ''>('')
  const [importing, setImporting] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  useEffect(() => { openUatWith(null) }, [])

  const loadRounds = useCallback(async () => {
    if (!projectId) return []
    const rows = await request<UatRound[]>(`/projects/${projectId}/uat`)
    setRounds(rows)
    setRoundId(current => rows.some(row => row.id === current) ? current : rows[0]?.id || '')
    return rows
  }, [projectId])

  useEffect(() => {
    loadRounds().catch(err => setError(err instanceof Error ? err.message : 'Could not load UAT results'))
  }, [loadRounds])

  const hasCoverage = Boolean(rounds?.some(row => row.coverage.total > 0))
  const overall = useUatOverall(hasCoverage ? projectId : '', rounds)
  const known = Boolean(rounds?.some(row => row.id === roundId))
  useEffect(() => {
    if (!projectId || !known) { setDetail(null); return }
    let live = true
    setDetail(null)
    request<UatDetail>(`/projects/${projectId}/uat/${roundId}`)
      .then(row => { if (live) { setDetail(row); setError('') } })
      .catch(err => { if (live) setError(err instanceof Error ? err.message : 'Could not load these results') })
    return () => { live = false }
  }, [projectId, roundId, known])

  const cases = detail?.results.cases || []
  const roles = useMemo(() => Array.from(new Set(cases.map(item => item.role).filter(Boolean))), [cases])
  const moduleRows = useMemo(() => {
    const rows = new Map<string, UatRound['modules'][number]>()
    for (const item of cases) {
      if (moduleRole && item.role !== moduleRole) continue
      const row = rows.get(item.module) || { module: item.module, total: 0, pass: 0, fail: 0, improve: 0, info: 0, blocked: 0 }
      row.total += 1; row[item.result] += 1
      rows.set(item.module, row)
    }
    return Array.from(rows.values())
  }, [cases, moduleRole])
  const levels = useMemo(() => ['critical', 'high', 'medium', 'low'].filter(level => cases.some(item => item.severity === level)), [cases])
  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return cases.filter(item => (!module || item.module === module) && (!result || item.result === result)
      && (!severity || item.severity === severity) && (!role || item.role === role)
      && (!needle || [item.ref, item.title, item.module, item.expected, item.actual, item.suggestion].join(' ').toLowerCase().includes(needle)))
  }, [cases, module, result, severity, role, search])
  useEffect(() => { setShown(PAGE) }, [filtered])

  if (!active) return <div className="empty-state panel"><h3>Choose a project first</h3><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>

  function clear() { setModule(''); setResult(''); setSeverity(''); setRole(''); setSearch('') }
  function focus(nextModule: string, nextResult: UatResult | '' = '', nextRole = '') { clear(); setModule(nextModule); setResult(nextResult); setRole(nextRole); setTab('checks') }

  async function importFile(file: File) {
    setImporting(true)
    try {
      const body = new FormData()
      body.append('file', file)
      const row = await request<UatRound>(`/projects/${projectId}/uat`, { method: 'POST', body })
      await loadRounds()
      clear(); setModuleRole(''); setRoundId(row.id); setTab('checks'); setError('')
      notify(`Imported ${row.total} checks from ${row.title}.`)
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Could not import this file', 'error')
    } finally { setImporting(false) }
  }

  const round = detail?.round
  const filtering = Boolean(module || result || severity || role || search)

  return <div className="page-stack uat-page">
    <div className="page-heading">
      <div>
        <h2>UAT Results</h2>
        <p>Results published from UAT Testing or imported from testing done outside PIOS. Bugs, improvements, observations and questions go to Findings for you to decide. These results stay separate from the quality score and Release readiness.</p>
      </div>
      <input ref={picker} type="file" accept=".zip,.json" hidden aria-label="UAT results file" onChange={event => {
        const file = event.target.files?.[0]; event.target.value = ''; if (file) void importFile(file)
      }} />
      <button className="primary-btn" disabled={importing} onClick={() => picker.current?.click()}><Upload size={15} />{importing ? 'Importing…' : 'Import results'}</button>
    </div>

    {error && <div className="warn-box" role="alert">{error}</div>}
    {!rounds && !error && <p className="muted">Loading UAT results…</p>}
    {rounds && rounds.length === 0 && <div className="empty-box">
      <div><strong>No UAT results yet.</strong> Import a UAT results file: a .zip with results.json and its screenshots, or a .json file without screenshots.</div>
    </div>}

    {rounds && rounds.length > 1 && <label className="findings-source">Round
      <select value={roundId} onChange={event => { clear(); setModuleRole(''); setRoundId(event.target.value) }}>
        {rounds.map(row => <option key={row.id} value={row.id}>{row.title}{row.tested_on ? ` · ${row.tested_on}` : ''}</option>)}
      </select></label>}

    {known && !detail && !error && <p className="muted">Loading checks…</p>}
    {detail && round && <>
      <section className="nb-card uat-summary">
        <div>
          <h3>{round.title}</h3>
          <small className="muted">{[round.tested_on, round.environment, detail.results.basis].filter(Boolean).join(' · ')}</small>
          {detail.results.scope && <p className="uat-scope">{detail.results.scope}</p>}
        </div>
        <div className="uat-tiles">
          <button className={cx('uat-tile', !filtering && tab === 'checks' && 'active')} onClick={() => focus('')}><b>{round.total}</b><span>Checks run</span></button>
          {RESULTS.filter(name => name !== 'blocked' || round.results.blocked > 0).map(name =>
            <button key={name} className={cx('uat-tile', `uat-${name}`, tab === 'checks' && result === name && 'active')} onClick={() => focus('', name)}><b>{round.results[name]}</b><span>{name === 'info' ? 'Observations' : RESULT_LABELS[name]}</span></button>)}
        </div>
        <div className="uat-facts">
          <span><b>Bugs by priority:</b> {bugLine(round)}</span>
          {round.coverage.total > 0 && <span><b>Workflow steps:</b> {round.coverage.done} of {round.coverage.total} done{round.coverage.partial ? `, ${round.coverage.partial} partly checked` : ''}{round.coverage.not_run ? `, ${round.coverage.not_run} not run` : ''}</span>}
          <span><b>For the team:</b> {round.findings.bugs} bugs · {round.findings.improvements} improvements · {round.findings.observations} observations · {round.findings.questions} questions</span>
        </div>
        <div><button className="secondary-btn" onClick={() => onNavigate('findings')}>Decide in Findings</button></div>
      </section>

      <div className="findings-tabs" role="tablist">
        {([['checks', 'Checks'], ...(roles.length > 1 ? [['roles', 'By role']] : []), ['modules', 'By module'], ['coverage', 'Workflow coverage'], ...(hasCoverage ? [['overall', 'Overall coverage']] : []), ['notes', 'Questions and notes'], ...(rounds && rounds.length > 1 ? [['rounds', 'Compare rounds']] : [])] as Array<[Tab, string]>).map(([id, label]) =>
          <button key={id} role="tab" aria-selected={tab === id} className={cx('flow-chip', tab === id && 'active')} onClick={() => setTab(id)}>{label}</button>)}
      </div>

      {tab === 'checks' && <>
        <div className="uat-filters">
          <input type="search" aria-label="Search checks" placeholder="Search checks" value={search} onChange={event => setSearch(event.target.value)} />
          <select aria-label="Module" value={module} onChange={event => setModule(event.target.value)}>
            <option value="">All modules</option>{round.modules.map(row => <option key={row.module} value={row.module}>{row.module}</option>)}
          </select>
          <select aria-label="Result" value={result} onChange={event => setResult(event.target.value as UatResult | '')}>
            <option value="">All results</option>{RESULTS.map(name => <option key={name} value={name}>{RESULT_LABELS[name]}</option>)}
          </select>
          <select aria-label="Priority" value={severity} onChange={event => setSeverity(event.target.value)}>
            <option value="">Any priority</option>{levels.map(level => <option key={level} value={level}>{severityLabel(level)}</option>)}
          </select>
          <select aria-label="Role" value={role} onChange={event => setRole(event.target.value)}>
            <option value="">All roles</option>{roles.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
          {filtering && <button className="secondary-btn" onClick={clear}>Clear filters</button>}
        </div>
        <p className="muted uat-count">Showing {Math.min(shown, filtered.length)} of {filtered.length} checks</p>
        {filtered.length === 0 ? <div className="empty-box">No checks match these filters.</div> : <ul className="findings-list">
          {filtered.slice(0, shown).map(item => <CheckRow key={item.id} item={item} projectId={projectId} roundId={round.id} decision={detail.decisions[`case:${item.id}`]} />)}
        </ul>}
        {shown < filtered.length && <div><button className="secondary-btn" onClick={() => setShown(value => value + PAGE)}>Show more checks</button></div>}
      </>}

      {tab === 'roles' && ((round.roles || []).length > 1 ? <>
        <section className="nb-card"><UatRoles roles={round.roles || []} onOpen={(name, next) => focus('', next || '', name)} /></section>
        <section className="nb-card uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Failed checks by module</th>{roles.map(name => <th key={name}>{name}</th>)}</tr></thead>
          <tbody>{round.modules.filter(row => row.fail > 0).map(row => <tr key={row.module}>
            <td><button className="uat-cell" onClick={() => focus(row.module, 'fail')}>{row.module}</button></td>
            {roles.map(name => {
              const failed = cases.filter(item => item.module === row.module && item.role === name && item.result === 'fail').length
              return <td key={name}>{failed ? <button className="uat-cell uat-red" onClick={() => focus(row.module, 'fail', name)}>{failed}</button> : 0}</td>
            })}
          </tr>)}
          {round.results.fail === 0 && <tr><td colSpan={roles.length + 1}>No checks failed in this round.</td></tr>}
          </tbody>
        </table></section>
      </> : <div className="empty-box">This round covers only one role.</div>)}

      {tab === 'modules' && roles.length > 1 && <div className="findings-tabs">
        <button className={cx('flow-chip', !moduleRole && 'active')} onClick={() => setModuleRole('')}>All roles</button>
        {roles.map(name => <button key={name} className={cx('flow-chip', moduleRole === name && 'active')} onClick={() => setModuleRole(name)}>{name}</button>)}
      </div>}
      {tab === 'modules' && <section className="nb-card uat-table-wrap"><table className="uat-table">
        <thead><tr><th>Module</th><th>Checks</th><th>Passed</th><th>Failed</th><th>Can improve</th><th>Observations</th>{round.results.blocked > 0 && <th>Blocked</th>}</tr></thead>
        <tbody>{moduleRows.map(row => <tr key={row.module}>
          <td><button className="uat-cell" onClick={() => focus(row.module, '', moduleRole)}>{row.module}</button></td>
          <td>{row.total}</td>
          {RESULTS.filter(name => name !== 'blocked' || round.results.blocked > 0).map(name => <td key={name}>{row[name] ? <button className={cx('uat-cell', name === 'fail' && 'uat-red')} onClick={() => focus(row.module, name, moduleRole)}>{row[name]}</button> : 0}</td>)}
        </tr>)}</tbody>
      </table></section>}

      {tab === 'coverage' && (round.coverage.total === 0 ? <div className="empty-box">This round has no workflow coverage.</div> : <>
        <div className="findings-tabs">
          <button className={cx('flow-chip', !coverState && 'active')} onClick={() => setCoverState('')}>All <small>{round.coverage.total}</small></button>
          {(['done', 'partial', 'not_run'] as UatCoverageState[]).map(state => <button key={state} className={cx('flow-chip', coverState === state && 'active')} onClick={() => setCoverState(state)}>{COVERAGE_LABELS[state]} <small>{round.coverage[state]}</small></button>)}
        </div>
        <section className="nb-card uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Module</th><th>Step</th><th>Status</th><th>Note</th></tr></thead>
          <tbody>{detail.results.coverage.filter(step => !coverState || step.state === coverState).map((step, index) => <tr key={index}>
            <td>{step.module}</td><td>{step.step ? `${step.step}. ` : ''}{step.action}</td>
            <td><span className={`status-badge ${COVERAGE_TONES[step.state]}`}>{COVERAGE_LABELS[step.state]}</span></td><td>{step.note}</td>
          </tr>)}
          {coverState && round.coverage[coverState] === 0 && <tr><td colSpan={4}>No workflow steps have this status.</td></tr>}
          </tbody>
        </table></section>
      </>)}

      {tab === 'overall' && (overall?.overall?.total ? <UatOverallView overall={overall.overall} startModule={start?.coverModule} startOpen={start?.overall} />
        : overall?.failed ? <div className="warn-box" role="alert">Could not load the overall coverage.</div>
        : overall ? <div className="empty-box">No round has workflow coverage yet.</div>
        : <p className="muted">Loading overall coverage…</p>)}

      {tab === 'notes' && <div className="uat-notes">
        {detail.results.summary && <section className="nb-card"><h3>Summary</h3><p className="findings-detail">{detail.results.summary}</p></section>}
        <Lines title="Most urgent problems" lines={detail.results.urgent} />
        <Lines title="Questions" lines={detail.results.questions} />
        <Lines title="Improvements across the application" lines={detail.results.improvements} />
        <Lines title="General observations" lines={detail.results.observations} />
        <Lines title="Still to test" lines={detail.results.remaining} />
        <Lines title="Notes" lines={detail.results.notes} />
        {detail.results.records.length > 0 && <section className="nb-card"><details>
          <summary>Test records created ({detail.results.records.length})</summary>
          <ul className="uat-lines">{detail.results.records.map((record, index) => <li key={index}>{record.module ? `${record.module}: ` : ''}{record.name}</li>)}</ul>
        </details></section>}
      </div>}

      {tab === 'rounds' && rounds && <section className="nb-card uat-table-wrap"><table className="uat-table">
        <thead><tr><th>Round</th><th>Tested</th><th>Checks</th><th>Passed</th><th>Failed</th><th>Can improve</th><th>Observation</th><th>Workflow steps done</th></tr></thead>
        <tbody>{rounds.map(row => <tr key={row.id}>
          <td>{row.title}</td><td>{row.tested_on || '—'}</td><td>{row.total}</td>
          <td>{row.results.pass} ({Math.round(row.results.pass * 100 / row.total)}%)</td>
          <td>{row.results.fail}</td><td>{row.results.improve}</td><td>{row.results.info}</td>
          <td>{row.coverage.total ? `${row.coverage.done} of ${row.coverage.total}` : '—'}</td>
        </tr>)}</tbody>
      </table></section>}
    </>}
  </div>
}

function Lines({ title, lines }: { title: string; lines: string[] }) {
  if (!lines.length) return null
  return <section className="nb-card"><h3>{title} ({lines.length})</h3><ol className="uat-lines">{lines.map((line, index) => <li key={index}>{line}</li>)}</ol></section>
}

function CheckRow({ item, projectId, roundId, decision }: { item: UatCase; projectId: string; roundId: string; decision?: string }) {
  const [open, setOpen] = useState(false)
  return <li className="nb-card findings-item uat-check">
    <button className="uat-check-head" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      <span className="findings-meta">
        <span className={`status-badge ${RESULT_TONES[item.result]}`}>{RESULT_LABELS[item.result]}</span>
        {item.severity && <span className={`agent-sev sev-${item.severity}`}>{severityLabel(item.severity)}</span>}
        <small className="muted">{[item.ref, item.module, item.role, item.type].filter(Boolean).join(' · ')}</small>
        {decision && <small className="muted">· Decided: {DECIDED[decision] || decision}</small>}
      </span>
      <span className="uat-check-title"><b className="findings-title">{item.title}</b><small>{open ? 'Hide details' : 'Details'}</small></span>
    </button>
    {item.actual && <p className="findings-detail">{item.actual}</p>}
    {open && <div className="uat-check-body">
      {item.expected && <p className="findings-detail"><b>Expected:</b> {item.expected}</p>}
      {item.suggestion && <p className="findings-detail"><b>Suggested action:</b> {item.suggestion}</p>}
      {item.steps.length > 0 && <><b className="uat-label">Steps</b><ol className="findings-steps">{item.steps.map((step, index) => <li key={index}>{step}</li>)}</ol></>}
      {item.screenshots.length > 0 && <div className="uat-shots">{item.screenshots.map(name => {
        const src = `${API}/projects/${projectId}/uat/${roundId}/screenshots/${encodeURIComponent(name)}`
        return <a key={name} href={src} target="_blank" rel="noreferrer"><img src={src} alt={`Screenshot for ${item.ref}`} loading="lazy" /></a>
      })}</div>}
    </div>}
  </li>
}
