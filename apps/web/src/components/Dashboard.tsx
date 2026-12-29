import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowRight, BarChart3, RefreshCw } from 'lucide-react'
import { request } from '../lib/api'
import type { DashboardCoverage, DashboardOverview, DashboardProject, DashboardProjectDetail, RunBucket, TrendDay } from '../lib/types'
import { cx, resultLabel, resultTone, scenarioTypeLabel, time } from '../lib/ui'
import { LoadingPanel } from './Scan'
import { ModuleCards } from './HomeParts'
import type { Tone } from './HomeParts'

const RUN_SEGMENTS = [
  { key: 'passed', label: 'Passed', className: 'seg-pass' },
  { key: 'failed', label: 'Failed', className: 'seg-fail' },
  { key: 'blocked', label: 'Blocked', className: 'seg-blocked' },
  { key: 'not_verified', label: 'Not verified', className: 'seg-notverified' },
  { key: 'skipped', label: 'Skipped', className: 'seg-skipped' },
  { key: 'not_run', label: 'Not run', className: 'seg-notrun' },
] as const

type SortKey = 'name' | 'stage' | 'requirements' | 'cases' | 'coverage' | 'executed' | 'pass_rate' | 'waiting' | 'last_run'

const percent = (part: number, whole: number) => whole ? Math.round((part / whole) * 100) : 0
const executedCount = (bucket: RunBucket) => bucket.passed + bucket.failed + bucket.blocked + bucket.skipped + (bucket.not_verified || 0)
const passRate = (bucket: RunBucket) => percent(bucket.passed, executedCount(bucket))
const reqDecided = (item: DashboardProject) => item.requirements.approved + item.requirements.rejected
const scenDecided = (item: DashboardProject) => item.scenarios.total - item.scenarios.pending
const toDecide = (item: DashboardProject) => item.requirements.pending + item.scenarios.pending

type Portfolio = { reqDecided: number; reqTotal: number; reqPending: number; scenDecided: number; scenTotal: number; scenPending: number }

function portfolio(projects: DashboardProject[]): Portfolio {
  return projects.reduce((sum, item) => ({
    reqDecided: sum.reqDecided + reqDecided(item), reqTotal: sum.reqTotal + item.requirements.total, reqPending: sum.reqPending + item.requirements.pending,
    scenDecided: sum.scenDecided + scenDecided(item), scenTotal: sum.scenTotal + item.scenarios.total, scenPending: sum.scenPending + item.scenarios.pending,
  }), { reqDecided: 0, reqTotal: 0, reqPending: 0, scenDecided: 0, scenTotal: 0, scenPending: 0 })
}

function portfolioRelease(totals: DashboardOverview['totals'], mix: Portfolio): { label: string; tone: Tone; detail: string; go: boolean } {
  const ran = executedCount(totals.execution)
  if (totals.cases_approved === 0) return { label: 'Not started', tone: 'idle', detail: 'Approve test cases before testing can start.', go: false }
  if (mix.reqPending + mix.scenPending > 0) return { label: 'Needs decisions', tone: 'amber', detail: `${mix.reqPending} of ${mix.reqTotal} requirements and ${mix.scenPending} of ${mix.scenTotal} draft test cases are pending review.`, go: false }
  if (totals.execution.failed + totals.execution.blocked > 0) return { label: 'Not ready: failures', tone: 'red', detail: `${totals.execution.failed + totals.execution.blocked} failed or blocked run(s) need a fix or a retest.`, go: false }
  if (totals.execution.not_verified > 0) return { label: 'Not verified', tone: 'amber', detail: `${totals.execution.not_verified} run(s) have checks with no defined expected result. Define the expectation, then re-run.`, go: false }
  if (totals.execution.not_run > 0 || ran === 0) return { label: 'Testing in progress', tone: 'amber', detail: `${totals.execution.not_run || totals.cases_approved} approved test case(s) not run yet.`, go: false }
  return { label: 'Ready for release', tone: 'green', detail: 'Every approved test case has a passing run.', go: true }
}

export function Dashboard({ activeId, onOpenProject }: { activeId: string; onOpenProject: (id: string) => void }) {
  const [overview, setOverview] = useState<DashboardOverview | null>(null)
  const [detail, setDetail] = useState<DashboardProjectDetail | null>(null)
  const [selectedId, setSelectedId] = useState(activeId)
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState('')
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: 'name', dir: 1 })
  const [showArchived, setShowArchived] = useState(false)

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try { setOverview(await request<DashboardOverview>('/dashboard')) }
    catch (err) { setError(err instanceof Error ? err.message : 'Could not load the dashboard') }
    finally { setLoading(false) }
  }, [])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!overview) return
    if (!selectedId || !overview.projects.some(item => item.project_id === selectedId)) {
      setSelectedId(overview.projects.find(item => item.status !== 'Archived')?.project_id || overview.projects[0]?.project_id || '')
    }
  }, [overview, selectedId])

  useEffect(() => {
    if (!selectedId) { setDetail(null); return }
    setDetailLoading(true)
    request<DashboardProjectDetail>(`/dashboard/projects/${selectedId}`)
      .then(setDetail)
      .catch(() => setDetail(null))
      .finally(() => setDetailLoading(false))
  }, [selectedId])

  const rows = useMemo(() => {
    const list = (overview?.projects || []).filter(item => showArchived || item.status !== 'Archived')
    const value = (item: DashboardProject): string | number => {
      switch (sort.key) {
        case 'name': return item.project_name.toLowerCase()
        case 'stage': return item.stage
        case 'requirements': return percent(reqDecided(item), item.requirements.total)
        case 'cases': return percent(scenDecided(item), item.scenarios.total)
        case 'coverage': return percent(item.coverage.with_test_cases, item.coverage.approved_requirements)
        case 'executed': return percent(executedCount(item.execution), item.execution.total)
        case 'pass_rate': return passRate(item.execution)
        case 'waiting': return toDecide(item)
        case 'last_run': return item.last_run_at || ''
      }
    }
    return [...list].sort((left, right) => {
      const a = value(left); const b = value(right)
      return (a < b ? -1 : a > b ? 1 : 0) * sort.dir
    })
  }, [overview, sort, showArchived])

  if (loading && !overview) return <LoadingPanel title="Loading dashboard" detail="Collecting progress for every project." />
  if (error) return <div className="empty-state panel"><h3>Dashboard unavailable</h3><p>{error}</p><button className="primary-btn" onClick={load}>Try again</button></div>
  if (!overview || overview.projects.length === 0) return <div className="empty-state panel"><div className="empty-graphic"><BarChart3 size={28} /></div><h3>No projects yet</h3><p>Create a project from the project switcher to see it here.</p></div>

  const { totals } = overview
  const mix = portfolio(overview.projects.filter(item => item.status !== 'Archived'))
  const release = portfolioRelease(totals, mix)
  const ranAll = executedCount(totals.execution)
  const findingsOpen = totals.open_questions + totals.open_gaps + totals.open_risks
  const archivedCount = overview.projects.filter(item => item.status === 'Archived').length
  const toggleSort = (key: SortKey) => setSort(current => current.key === key ? { key, dir: current.dir === 1 ? -1 : 1 } : { key, dir: key === 'name' || key === 'stage' ? 1 : -1 })
  const sortHead = (key: SortKey, label: string) => <th><button type="button" className={cx('sort-head', sort.key === key && 'active')} onClick={() => toggleSort(key)}>{label}{sort.key === key ? (sort.dir === 1 ? ' ▲' : ' ▼') : ''}</button></th>

  return <div className="dash-neon">
    <div className="page-heading">
      <div><h2>All projects</h2><p>Progress across all active projects. Start with the numbers, then pick a project in the table to see its details.</p></div>
      <div className="heading-actions"><button className="secondary-btn" title="Reload every number on this page." onClick={load} disabled={loading}><RefreshCw size={14} />Refresh</button></div>
    </div>

    <div className={`dash-release tone-${release.tone}`}>
      <div className={`release-mark tone-${release.tone}`}>{release.go ? 'GO' : release.tone === 'red' ? 'NO GO' : release.tone === 'amber' ? 'HOLD' : 'TBD'}</div>
      <div><b>Release readiness: {release.label}</b><p>{release.detail}</p></div>
    </div>

    <div className="kpi-grid">
      <Kpi label="Active projects" value={totals.active_projects} sub={`${totals.projects} total`} />
      <Kpi label="Requirements decided" value={`${percent(mix.reqDecided, mix.reqTotal)}%`} sub={`${mix.reqDecided} of ${mix.reqTotal} · ${mix.reqPending} pending review`} bar={percent(mix.reqDecided, mix.reqTotal)} />
      <Kpi label="Test cases reviewed" value={`${percent(mix.scenDecided, mix.scenTotal)}%`} sub={`${mix.scenDecided} of ${mix.scenTotal} · ${mix.scenPending} pending review`} bar={percent(mix.scenDecided, mix.scenTotal)} />
      <Kpi label="Test cases run" value={`${percent(ranAll, totals.execution.total)}%`} sub={`${ranAll} of ${totals.execution.total} approved test cases`} bar={percent(ranAll, totals.execution.total)} />
      <Kpi label="Pass rate" value={ranAll ? `${passRate(totals.execution)}%` : '—'} sub={ranAll ? `${totals.execution.passed} passed of ${ranAll} run${ranAll < 10 ? ' · too few to judge' : ''}` : 'No runs recorded yet'} tone={ranAll >= 10 ? (passRate(totals.execution) >= 90 ? 'good' : passRate(totals.execution) >= 70 ? 'warn' : 'bad') : undefined} />
      <Kpi label="Open findings" value={findingsOpen} sub={`${totals.open_questions} questions · ${totals.open_gaps} gaps · ${totals.open_risks} risks`} tone={findingsOpen ? 'warn' : 'good'} />
    </div>

    <section className="panel">
      <div className="panel-heading"><div><h3>Projects</h3><p>Click a column to sort. Click a row for project details.</p></div>
        {archivedCount > 0 && <label className="inline-check push-right"><input type="checkbox" checked={showArchived} onChange={event => setShowArchived(event.target.checked)} />Show archived ({archivedCount})</label>}
      </div>
      <div className="dash-table-wrap">
        <table className="dash-table">
          <thead><tr>{sortHead('name', 'Project')}{sortHead('stage', 'Stage')}{sortHead('requirements', 'Requirements')}{sortHead('cases', 'Test design')}{sortHead('coverage', 'Coverage')}{sortHead('executed', 'Run')}{sortHead('pass_rate', 'Pass rate')}{sortHead('waiting', 'Pending review')}{sortHead('last_run', 'Last run')}</tr></thead>
          <tbody>{rows.map(item => {
            const ran = executedCount(item.execution)
            return <tr key={item.project_id} className={cx(item.project_id === selectedId && 'selected')} onClick={() => setSelectedId(item.project_id)}>
              <td><b>{item.project_name}</b>{item.status === 'Archived' && <span className="status-badge muted">Archived</span>}<small className="cell-sub">{item.source_file || 'No document'}</small></td>
              <td><StageBadge stage={item.stage} /></td>
              <td><MiniBar value={percent(reqDecided(item), item.requirements.total)} /><small className="cell-sub">{reqDecided(item)} of {item.requirements.total} decided</small></td>
              <td><MiniBar value={percent(scenDecided(item), item.scenarios.total)} /><small className="cell-sub">{scenDecided(item)} of {item.scenarios.total} reviewed</small></td>
              <td><MiniBar value={percent(item.coverage.with_test_cases, item.coverage.approved_requirements)} /><small className="cell-sub">{percent(item.coverage.with_test_cases, item.coverage.approved_requirements)}% of approved reqs</small></td>
              <td><StackBar bucket={item.execution} /><small className="cell-sub">{ran} of {item.execution.total} run</small></td>
              <td><b>{ran ? `${passRate(item.execution)}%` : '—'}</b><small className="cell-sub">{ran ? `${item.execution.passed} of ${ran} passed` : 'Not run yet'}</small></td>
              <td><b>{toDecide(item)}</b><small className="cell-sub">of {item.requirements.total + item.scenarios.total} items</small></td>
              <td><small>{item.last_run_at ? time(item.last_run_at) : 'Not run yet'}</small></td>
            </tr>
          })}</tbody>
        </table>
      </div>
    </section>

    <details className="dash-section">
      <summary><b>Charts for all projects</b><small>Run results, coverage, priority, testing type and the last 30 days</small></summary>
      <div className="dash-grid two">
        <section className="panel">
          <div className="panel-heading"><div><h3>Run results</h3><p>Latest result of every approved test case, all projects.</p></div></div>
          <div className="donut-wrap"><Donut bucket={totals.execution} /><Legend bucket={totals.execution} /></div>
        </section>
        <section className="panel">
          <div className="panel-heading"><div><h3>Requirement coverage</h3><p>From approved requirements to fully passed, all projects.</p></div></div>
          <CoverageFunnel coverage={totals.coverage} />
        </section>
      </div>
      <div className="dash-grid two">
        <section className="panel">
          <div className="panel-heading"><div><h3>By priority</h3><p>Approved test cases and their latest result.</p></div></div>
          <BucketBars buckets={overview.by_priority} order={['P1', 'P2', 'P3']} tone="prio" />
        </section>
        <section className="panel">
          <div className="panel-heading"><div><h3>By testing type</h3><p>Approved test cases and their latest result.</p></div></div>
          <BucketBars buckets={overview.by_type} labeler={scenarioTypeLabel} tone="type" />
        </section>
      </div>
      <section className="panel">
        <div className="panel-heading"><div><h3>Runs over the last 30 days</h3><p>Every recorded run per day, with the daily pass rate as a line.</p></div></div>
        <TrendChart days={overview.trend} />
      </section>
    </details>

    <section className="panel dash-detail">
      <div className="panel-heading">
        <div><h3>Project details{detail ? `: ${detail.project_name}` : ''}</h3><p>{detail ? `${detail.stage} · ${detail.source_file || 'No document'}` : 'Select a project above.'}</p></div>
        <div className="heading-actions push-right">
          <select aria-label="Project for details" value={selectedId} onChange={event => setSelectedId(event.target.value)}>{overview.projects.map(item => <option key={item.project_id} value={item.project_id}>{item.project_name}{item.status === 'Archived' ? ' · Archived' : ''}</option>)}</select>
          {detail && <button className="primary-btn" title="Switch to this project and open its Overview." onClick={() => onOpenProject(detail.project_id)}>Open project<ArrowRight size={14} /></button>}
        </div>
      </div>
      {detailLoading && !detail ? <LoadingPanel title="Loading project details" detail="Reading sections, failures, and open findings." /> : detail ? <ProjectDetail detail={detail} /> : <div className="empty-inline">Could not load details for this project. Choose Refresh at the top of the page to try again.</div>}
    </section>

    <details className="dash-section">
      <summary><b>PIOS modules and agents</b><small>Which parts of PIOS are built, and which agents are ready</small></summary>
      <ModuleCards />
    </details>
  </div>
}

export function ProjectDetail({ detail }: { detail: DashboardProjectDetail }) {
  const [findingKind, setFindingKind] = useState<'all' | 'question' | 'gap' | 'risk'>('all')
  const findings = detail.findings.filter(item => findingKind === 'all' || item.kind === findingKind)
  const ran = executedCount(detail.execution)
  return <div className="dash-detail-body">
    <div className="kpi-grid compact">
      <Kpi label="Requirements decided" value={`${reqDecided(detail)} / ${detail.requirements.total}`} sub={`${detail.requirements.approved} approved · ${detail.requirements.rejected} rejected · ${detail.requirements.pending} pending review`} />
      <Kpi label="Test cases reviewed" value={`${scenDecided(detail)} / ${detail.scenarios.total}`} sub={`${detail.scenarios.approved} approved · ${detail.scenarios.pending} pending review`} />
      <Kpi label="Coverage" value={`${percent(detail.coverage.with_test_cases, detail.coverage.approved_requirements)}%`} sub={`${detail.coverage.with_test_cases} of ${detail.coverage.approved_requirements} approved reqs`} />
      <Kpi label="Test cases run" value={`${percent(ran, detail.execution.total)}%`} sub={`${ran} of ${detail.execution.total} approved test cases`} />
      <Kpi label="Pass rate" value={ran ? `${passRate(detail.execution)}%` : '—'} sub={ran ? `${detail.execution.passed} passed of ${ran} run` : 'No runs yet'} />
      <Kpi label="Open findings" value={detail.findings.length} sub={`${detail.open_questions} questions · ${detail.open_gaps} gaps · ${detail.open_risks} risks`} />
    </div>

    <div className="dash-grid two">
      <div className="dash-subpanel">
        <h4>Run results</h4>
        <div className="donut-wrap"><Donut bucket={detail.execution} /><Legend bucket={detail.execution} /></div>
      </div>
      <div className="dash-subpanel">
        <h4>Requirement coverage</h4>
        <CoverageFunnel coverage={detail.coverage} />
      </div>
    </div>

    <div className="dash-subpanel">
      <h4>Progress by document section</h4>
      {detail.sections.length ? <div className="dash-table-wrap"><table className="dash-table compact">
        <thead><tr><th>Section</th><th>Requirements</th><th>Test cases</th><th>Run</th><th>Pass rate</th></tr></thead>
        <tbody>{detail.sections.map(item => {
          const reqTotal = item.requirements_approved + item.requirements_pending
          const sectionRan = executedCount(item.cases)
          return <tr key={item.section}>
            <td><b>{item.section}</b></td>
            <td><MiniBar value={percent(item.requirements_approved, reqTotal)} /><small className="cell-sub">{item.requirements_approved} approved · {item.requirements_pending} pending review</small></td>
            <td><b>{item.cases.total}</b><small className="cell-sub">approved test cases</small></td>
            <td><StackBar bucket={item.cases} /><small className="cell-sub">{sectionRan} of {item.cases.total} run</small></td>
            <td><b>{sectionRan ? `${passRate(item.cases)}%` : '—'}</b></td>
          </tr>
        })}</tbody>
      </table></div> : <div className="empty-inline">No sections yet. Upload a document first.</div>}
    </div>

    <div className="dash-grid two">
      <div className="dash-subpanel">
        <h4>Failed and blocked tests ({detail.failures.length})</h4>
        {detail.failures.length ? <ul className="dash-list">{detail.failures.map(item => <li key={item.id}>
          <span className={cx('status-badge', resultTone(item.status))}>{resultLabel(item.status)}</span>
          <div><b className="short-id">{item.display_id}</b><p>{item.title}</p><small>Source: {item.section}{item.page_ref ? ` · ${item.page_ref}` : ''} · Run {time(item.executed_at)}</small>{item.notes && <small className="dash-note">{item.notes}</small>}<small>Screenshots and logs: open the test case in Run Tests.</small></div>
        </li>)}</ul> : <div className="empty-inline">{ran ? `None. All ${ran} run test cases passed, were skipped, or are not verified.` : 'Nothing has been run yet. Results appear here after you record them in Run Tests.'}</div>}
      </div>
      <div className="dash-subpanel">
        <div className="dash-subpanel-head"><h4>Open findings ({detail.findings.length})</h4>
          <div className="filter-group">{(['all', 'question', 'gap', 'risk'] as const).map(kind => <button key={kind} className={cx(findingKind === kind && 'selected')} onClick={() => setFindingKind(kind)}>{kind === 'all' ? 'All' : kind === 'question' ? 'Questions' : kind === 'gap' ? 'Gaps' : 'Risks'}</button>)}</div>
        </div>
        {findings.length ? <ul className="dash-list">{findings.map((item, index) => <li key={`${item.kind}-${index}`}>
          <span className={cx('status-badge', item.kind === 'risk' ? 'danger' : 'warning')}>{item.kind === 'question' ? 'Question' : item.kind === 'gap' ? 'Gap' : 'Risk'}</span>
          <div><b>{item.title}</b><p>{item.description}</p>{item.source_refs.length > 0 && <small>{item.source_refs.slice(0, 3).join(' · ')}</small>}</div>
        </li>)}</ul> : <div className="empty-inline">{findingKind === 'all' ? 'No open questions, gaps or risks. New ones appear when a document is uploaded and reviewed.' : 'None of this kind are open. Choose All to see the rest.'}</div>}
      </div>
    </div>

    <div className="dash-subpanel">
      <h4>Runs over the last 30 days</h4>
      <TrendChart days={detail.trend} />
    </div>
  </div>
}

function Kpi({ label, value, sub, bar, tone }: { label: string; value: string | number; sub: string; bar?: number; tone?: 'good' | 'warn' | 'bad' }) {
  return <div className={cx('kpi-card', tone && `tone-${tone}`)}>
    <span>{label}</span>
    <b>{value}</b>
    {bar !== undefined && <div className="mini-bar"><span style={{ width: `${bar}%` }} /></div>}
    <small>{sub}</small>
  </div>
}

function StageBadge({ stage }: { stage: string }) {
  const kind = stage === 'Executed' || stage === 'Ready to run' ? 'success' : stage === 'Has failures' ? 'danger' : 'warning'
  return <span className={cx('status-badge', kind)}>{stage}</span>
}

function MiniBar({ value }: { value: number }) {
  return <div className="mini-bar" title={`${value}%`}><span style={{ width: `${value}%` }} /></div>
}

function StackBar({ bucket }: { bucket: RunBucket }) {
  const total = bucket.total || 0
  return <div className="exec-bar stack" title={RUN_SEGMENTS.map(seg => `${seg.label}: ${bucket[seg.key]}`).join(' · ')}>
    {total > 0 && RUN_SEGMENTS.map(seg => bucket[seg.key] > 0 && <span key={seg.key} className={seg.className} style={{ width: `${(bucket[seg.key] / total) * 100}%` }} />)}
  </div>
}

function Legend({ bucket }: { bucket: RunBucket }) {
  return <ul className="chart-legend">{RUN_SEGMENTS.map(seg => <li key={seg.key}><span className={cx('legend-dot', seg.className)} />{seg.label}<b>{bucket[seg.key]}</b><small>{percent(bucket[seg.key], bucket.total)}%</small></li>)}</ul>
}

function Donut({ bucket }: { bucket: RunBucket }) {
  const radius = 52
  const circumference = 2 * Math.PI * radius
  const total = bucket.total || 0
  let offset = 0
  const ran = executedCount(bucket)
  return <svg className="donut" viewBox="0 0 140 140" role="img" aria-label={`${ran} of ${total} run, ${passRate(bucket)}% passed`}>
    <circle cx="70" cy="70" r={radius} className="donut-track" />
    {total > 0 && RUN_SEGMENTS.map(seg => {
      const length = (bucket[seg.key] / total) * circumference
      if (!length) return null
      const circle = <circle key={seg.key} cx="70" cy="70" r={radius} className={cx('donut-seg', seg.className)} strokeDasharray={`${length} ${circumference - length}`} strokeDashoffset={-offset} transform="rotate(-90 70 70)" />
      offset += length
      return circle
    })}
    <text x="70" y="66" textAnchor="middle" className="donut-value">{ran ? `${passRate(bucket)}%` : '0%'}</text>
    <text x="70" y="84" textAnchor="middle" className="donut-label">{ran ? 'pass rate' : 'not run yet'}</text>
  </svg>
}

function CoverageFunnel({ coverage }: { coverage: DashboardCoverage }) {
  const base = coverage.approved_requirements
  const steps = [
    { label: 'Approved requirements', value: coverage.approved_requirements },
    { label: 'Have approved test cases', value: coverage.with_test_cases },
    { label: 'At least one test run', value: coverage.executed },
    { label: 'All test cases passed', value: coverage.all_passed },
  ]
  return <div className="funnel-bars">{steps.map(step => <div key={step.label} className="funnel-bar-row">
    <span>{step.label}</span>
    <div className="funnel-bar"><span style={{ width: `${percent(step.value, base)}%` }} /></div>
    <b>{step.value}</b><small>{percent(step.value, base)}%</small>
  </div>)}</div>
}

function BucketBars({ buckets, order, labeler, tone }: { buckets: Record<string, RunBucket>; order?: string[]; labeler?: (key: string) => string; tone: 'prio' | 'type' }) {
  const keys = (order || Object.keys(buckets).sort((a, b) => (buckets[b]?.total || 0) - (buckets[a]?.total || 0))).filter(key => buckets[key]?.total)
  const max = Math.max(1, ...keys.map(key => buckets[key].total))
  if (!keys.length) return <div className="empty-inline">No approved test cases yet. Approve drafts on Test design to see them here.</div>
  return <div className="bucket-bars">
    {keys.map(key => <div key={key} className={`bucket-row ${tone}-${key.toLowerCase()} type-${key}`}>
      <span><span className="type-dot" />{labeler ? labeler(key) : key}</span>
      <div className="bucket-track"><div style={{ width: `${(buckets[key].total / max) * 100}%` }}><StackBar bucket={buckets[key]} /></div></div>
      <b>{buckets[key].total}</b>
    </div>)}
    <ul className="chart-legend inline">{RUN_SEGMENTS.map(seg => <li key={seg.key}><span className={cx('legend-dot', seg.className)} />{seg.label}</li>)}</ul>
  </div>
}

function TrendChart({ days }: { days: TrendDay[] }) {
  const width = 720
  const height = 180
  const pad = { top: 12, right: 36, bottom: 24, left: 32 }
  const totals = days.map(day => day.passed + day.failed + day.blocked + day.skipped + (day.not_verified || 0))
  const max = Math.max(1, ...totals)
  const innerWidth = width - pad.left - pad.right
  const innerHeight = height - pad.top - pad.bottom
  const slot = innerWidth / Math.max(1, days.length)
  const barWidth = Math.max(2, slot * 0.62)
  const anyRuns = totals.some(Boolean)
  const linePoints = days.map((day, index) => {
    const total = totals[index]
    if (!total) return null
    const x = pad.left + index * slot + slot / 2
    const y = pad.top + innerHeight - (day.passed / total) * innerHeight
    return `${x},${y}`
  }).filter(Boolean).join(' ')
  const segments: { key: keyof TrendDay; className: string }[] = [
    { key: 'passed', className: 'seg-pass' }, { key: 'failed', className: 'seg-fail' }, { key: 'blocked', className: 'seg-blocked' }, { key: 'not_verified', className: 'seg-notverified' }, { key: 'skipped', className: 'seg-skipped' },
  ]
  const activeDays = days.filter((_, index) => totals[index] > 0)
  const range = days.length ? `${new Date(days[0].date).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })} – ${new Date(days[days.length - 1].date).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}` : ''
  return <div className="trend-wrap">
    <div className="trend-caption"><span>Bars: number of runs recorded per day (left axis)</span><span>Line: share of that day's runs that passed (right axis, %)</span>{range && <span>{range}</span>}</div>
    <svg className="trend-chart" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label="Runs per day over the last 30 days">
      {[0, 0.5, 1].map(tick => <g key={tick}>
        <line x1={pad.left} x2={width - pad.right} y1={pad.top + innerHeight * (1 - tick)} y2={pad.top + innerHeight * (1 - tick)} className="trend-grid" />
        <text x={pad.left - 6} y={pad.top + innerHeight * (1 - tick) + 4} textAnchor="end" className="trend-axis">{Math.round(max * tick)}</text>
        <text x={width - pad.right + 6} y={pad.top + innerHeight * (1 - tick) + 4} className="trend-axis">{Math.round(tick * 100)}%</text>
      </g>)}
      {days.map((day, index) => {
        let y = pad.top + innerHeight
        const x = pad.left + index * slot + (slot - barWidth) / 2
        return <g key={day.date}><title>{`${day.date}: ${day.passed} passed, ${day.failed} failed, ${day.blocked} blocked, ${day.not_verified || 0} not verified, ${day.skipped} skipped`}</title>
          {segments.map(seg => {
            const value = day[seg.key] as number
            if (!value) return null
            const h = (value / max) * innerHeight
            y -= h
            return <rect key={seg.key} x={x} y={y} width={barWidth} height={h} className={seg.className} rx={1.5} />
          })}
        </g>
      })}
      {linePoints && <polyline points={linePoints} className="trend-line" />}
      {days.map((day, index) => index % 5 === 0 || index === days.length - 1 ? <text key={day.date} x={pad.left + index * slot + slot / 2} y={height - 6} textAnchor="middle" className="trend-axis">{day.date.slice(5)}</text> : null)}
    </svg>
    <ul className="chart-legend inline">{RUN_SEGMENTS.filter(seg => seg.key !== 'not_run').map(seg => <li key={seg.key}><span className={cx('legend-dot', seg.className)} />{seg.label}</li>)}<li><span className="legend-line" />Pass rate</li></ul>
    {!anyRuns && <div className="trend-empty">No runs recorded in the last 30 days. Record results in Run Tests to see them here.</div>}
    {activeDays.length > 0 && <details className="trend-values"><summary>Exact values ({activeDays.length} day{activeDays.length === 1 ? '' : 's'} with runs)</summary>
      <table className="dash-table compact"><thead><tr><th>Date</th><th>Runs</th><th>Passed</th><th>Failed</th><th>Blocked</th><th>Not verified</th><th>Skipped</th><th>Pass rate</th></tr></thead>
        <tbody>{activeDays.map(day => {
          const total = day.passed + day.failed + day.blocked + day.skipped + (day.not_verified || 0)
          return <tr key={day.date}><td>{day.date}</td><td>{total}</td><td>{day.passed}</td><td>{day.failed}</td><td>{day.blocked}</td><td>{day.not_verified || 0}</td><td>{day.skipped}</td><td>{percent(day.passed, total)}%</td></tr>
        })}</tbody></table>
    </details>}
  </div>
}
