import { useEffect, useState } from 'react'
import { BarChart3, Check, Download, FileSpreadsheet, FolderGit2, Gauge, LockKeyhole } from 'lucide-react'
import { downloadFile, request } from '../lib/api'
import { activityKind, groupActivity, releaseState, timeAgo } from '../lib/activity'
import { focusStep, stepInfo, stepLabels } from '../lib/progress'
import type { StepKey } from '../lib/progress'
import type { Audit, DashboardProjectDetail, Project, ProjectSummary } from '../lib/types'
import { cx, time } from '../lib/ui'
import { AgentsPanel } from './AgentsPanel'
import { ReportsPanel } from './reports/ReportsPanel'
import { ProjectDetail } from './Dashboard'
import { modules } from './HomeParts'
import { LoadingPanel } from './Scan'
import type { Screen } from './Shell'

type Mutate = <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>

function NoProject({ onNavigate }: { onNavigate: (screen: Screen) => void }) {
  return <div className="empty-state panel"><div className="empty-graphic"><FolderGit2 size={28} /></div><h3>Choose a project first</h3><p>Pick the active project on the Dashboard.</p><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>
}

const rieSteps: StepKey[] = ['review', 'requirements', 'scenarios']

/** Document → Requirements → Test design: the three parts of Requirement Intelligence. */
export function RieTabs({ screen, summary, onNavigate }: { screen: Screen; summary: ProjectSummary | null; onNavigate: (screen: Screen) => void }) {
  const steps = summary ? stepInfo(summary) : null
  const focus = focusStep(summary)
  return <nav className="rie-tabs" aria-label="Requirements workflow">
    {rieSteps.map(key => {
      const info = steps?.[key]
      const state = !info ? 'waiting' : info.state === 'done' ? 'done' : focus === key ? 'focus' : info.state
      return <button key={key} className={cx('rie-tab', `is-${state}`, screen === key && 'active')} onClick={() => onNavigate(key)}>
        <span className="stage-mark" aria-hidden="true">{state === 'done' ? <Check size={11} strokeWidth={3} /> : state === 'waiting' ? <LockKeyhole size={9} /> : null}</span>
        <span>{stepLabels[key]}</span>
        {info && <small>{info.short}</small>}
      </button>
    })}
  </nav>
}

export function ReleasePage({ active, summary, dataVersion, onNavigate }: { active: Project | null; summary: ProjectSummary | null; dataVersion: number; onNavigate: (screen: Screen) => void }) {
  const [detail, setDetail] = useState<DashboardProjectDetail | null>(null)
  const [loadedAt, setLoadedAt] = useState<Date | null>(null)
  useEffect(() => {
    if (!active) return
    setDetail(null)
    request<DashboardProjectDetail>(`/dashboard/projects/${active.id}`).then(data => { setDetail(data); setLoadedAt(new Date()) }).catch(() => setDetail(null))
  }, [active, dataVersion])
  if (!active) return <NoProject onNavigate={onNavigate} />
  const release = summary ? releaseState(summary, summary.execution, detail?.flows) : null
  const checks = summary ? releaseChecks(summary, detail) : []
  const firstOpen = checks.find(check => !check.done)
  return <>
    <div className="page-heading"><div><h2>Release</h2><p>Is {active.name} ready to release? Based only on your approved requirements, approved tests, approved end-to-end flows and recorded runs.</p></div>
      <div className="heading-actions"><button className="secondary-btn" onClick={() => onNavigate('agents')}><Gauge size={14} />Ask the Release Manager agent</button></div>
    </div>
    {release && <div className={`dash-release tone-${release.tone}`}>
      <div className={`release-mark tone-${release.tone}`}>{release.go ? 'GO' : release.tone === 'red' ? 'NO GO' : release.tone === 'amber' ? 'HOLD' : 'TBD'}</div>
      <div><b>{release.label}</b><p>{release.detail}</p></div>
      {firstOpen && <button className="primary-btn push-right" onClick={() => onNavigate(firstOpen.screen)}>{firstOpen.action}</button>}
    </div>}
    {checks.length > 0 && <section className="panel">
      <div className="panel-heading"><div><h3>What readiness is based on</h3><p>Every check must be met for a Go. Missing checks are listed first.</p></div>{loadedAt && <span className="release-asof push-right">As of {loadedAt.toLocaleString()}</span>}</div>
      <ul className="release-blockers">{[...checks].sort((a, b) => Number(a.done) - Number(b.done)).map(check => <li key={check.label} className={cx(check.done && 'is-done')}>
        <span><span className={cx('status-badge', check.done ? 'success' : check.tone === 'red' ? 'danger' : 'warning')}>{check.done ? 'Met' : 'Missing'}</span> <b>{check.label}</b> · {check.value}</span>
        {!check.done && <button className="secondary-btn" onClick={() => onNavigate(check.screen)}>{check.action}</button>}
      </li>)}</ul>
    </section>}
    <section className="panel dash-neon">
      {detail ? <ProjectDetail detail={detail} /> : <LoadingPanel title="Loading release data" detail="Reading coverage, runs, failures and open findings." />}
    </section>
  </>
}

type ReleaseCheck = { label: string; value: string; done: boolean; tone: 'red' | 'amber'; screen: Screen; action: string }

function releaseChecks(summary: ProjectSummary, detail: DashboardProjectDetail | null): ReleaseCheck[] {
  const req = summary.requirements
  const scen = summary.scenarios
  const exec = summary.execution
  const ran = exec.total - exec.not_run
  const failures = exec.failed + exec.blocked
  const flows = detail?.flows
  const flowCheck: ReleaseCheck[] = flows && flows.approved > 0 ? [{
    label: 'End-to-end flows pass', value: `${flows.passed} of ${flows.approved} passed in their latest run${flows.not_run ? ` · ${flows.not_run} not run` : ''}`,
    done: flows.passed === flows.approved, tone: flows.failed ? 'red' : 'amber', screen: 'flows', action: 'Open End-to-End Flows',
  }] : []
  if (flowCheck.length && req.total === 0 && scen.total === 0) return flowCheck
  const checks: ReleaseCheck[] = [
    { label: 'Requirements reviewed', value: `${req.total - req.pending} of ${req.total} decided`, done: req.total > 0 && req.pending === 0, tone: 'amber', screen: 'requirements', action: 'Open Requirements' },
    { label: 'Test cases reviewed', value: `${scen.total - scen.pending} of ${scen.total} decided`, done: scen.approved > 0 && scen.pending === 0, tone: 'amber', screen: 'scenarios', action: 'Open Test design' },
  ]
  if (detail) checks.push({ label: 'Approved requirements have tests', value: `${detail.coverage.with_test_cases} of ${detail.coverage.approved_requirements} covered`, done: detail.coverage.approved_requirements > 0 && detail.coverage.with_test_cases === detail.coverage.approved_requirements, tone: 'amber', screen: 'scenarios', action: 'Open Test design' })
  checks.push(
    { label: 'Approved test cases run', value: `${ran} of ${exec.total} run`, done: exec.total > 0 && exec.not_run === 0, tone: 'amber', screen: 'cases', action: 'Open Run Tests' },
    { label: 'No failed or blocked tests', value: `${failures} of ${ran} failed or blocked`, done: ran > 0 && failures === 0, tone: 'red', screen: 'cases', action: 'Retest in Run Tests' },
    { label: 'Every check has an expected result', value: `${exec.not_verified} of ${ran} not verified`, done: exec.not_verified === 0, tone: 'amber', screen: 'cases', action: 'Open Run Tests' },
  )
  if (detail) checks.push({ label: 'No open risks in the document', value: `${detail.open_risks} open`, done: detail.open_risks === 0, tone: 'amber', screen: 'review', action: 'Open Document' })
  return [...checks, ...flowCheck]
}

export function AgentsPage({ active, summary, busy, mutate, onNavigate }: { active: Project | null; summary: ProjectSummary | null; busy: boolean; mutate: Mutate; onNavigate: (screen: Screen) => void }) {
  if (!active) return <NoProject onNavigate={onNavigate} />
  return <>
    <div className="page-heading"><div><h2>QA Agents</h2><p>The QA agents that run on this computer. Each one only suggests; nothing is used until you approve it. Connecting outside tools is planned.</p></div></div>
    <AgentsPanel projectId={active.id} summary={summary} busy={busy} mutate={mutate} defaultOpen />
  </>
}

export function EvidencePage({ active, dataVersion, onNavigate }: { active: Project | null; dataVersion: number; onNavigate: (screen: Screen) => void }) {
  const [rows, setRows] = useState<Audit[] | null>(null)
  const [kind, setKind] = useState('all')
  useEffect(() => {
    if (!active) return
    setRows(null)
    request<Audit[]>(`/projects/${active.id}/audit`).then(setRows).catch(() => setRows([]))
  }, [active, dataVersion])
  if (!active) return <NoProject onNavigate={onNavigate} />
  const shown = (rows ?? []).filter(row => kind === 'all' || activityKind(row.action) === kind).slice(0, 300)
  const byDay = new Map<string, Audit[]>()
  for (const row of shown) {
    const day = new Date(row.created_at).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
    byDay.set(day, [...(byDay.get(day) ?? []), row])
  }
  return <>
    <div className="page-heading"><div><h2>Evidence & History</h2><p>Every upload, decision, run and agent action on {active.name}, newest first. This log is kept on this computer and cannot be edited.</p></div>
      <div className="heading-actions"><div className="filter-group">{[['all', 'All'], ['document', 'Document'], ['decision', 'Decisions'], ['run', 'Runs'], ['agent', 'Agents'], ['project', 'Project']].map(([key, label]) => <button key={key} className={cx(kind === key && 'selected')} onClick={() => setKind(key)}>{label}</button>)}</div></div>
    </div>
    {rows === null ? <LoadingPanel title="Loading history" detail="Reading the audit log." /> : shown.length === 0 ? <div className="empty-state panel"><h3>{kind === 'all' ? 'No history yet' : 'Nothing of this kind yet'}</h3><p>{kind === 'all' ? 'Upload a product document to start. Every upload, decision, run and agent action is then recorded here automatically.' : 'Choose All to see every recorded action.'}</p>{kind === 'all' && <button className="primary-btn" onClick={() => onNavigate('review')}>Go to Document</button>}</div> :
      <section className="panel evidence-list">{[...byDay.entries()].map(([day, items]) => <div key={day} className="evidence-day">
        <h4>{day}</h4>
        <ul>{groupActivity(items, 300).map(group => <li key={group.id}>
          <span className={`evidence-kind kind-${activityKind(group.action)}`} />
          <b>{group.label}</b>
          {group.times > 1 && <span className="evidence-count">× {group.times}</span>}
          <small title={time(group.at)}>{timeAgo(group.at)}</small>
        </li>)}</ul>
      </div>)}</section>}
  </>
}

export function ReportsPage({ active, notify, onNavigate }: { active: Project | null; notify: (text: string, kind?: 'success' | 'error') => void; onNavigate: (screen: Screen) => void }) {
  if (!active) return <NoProject onNavigate={onNavigate} />
  async function exportExcel() {
    if (!active) return
    try { await downloadFile(`/projects/${active.id}/export.xlsx`, `${active.name}-scenarios-test-cases.xlsx`); notify('Excel export downloaded.') }
    catch (error) { notify(error instanceof Error ? error.message : 'Excel export failed', 'error') }
  }
  const reports = [
    { icon: FileSpreadsheet, title: 'Test cases workbook (Excel)', detail: 'Approved test cases with numbered steps, ready to share.', action: 'Download', run: exportExcel },
    { icon: Gauge, title: 'Release report', detail: 'Release readiness, coverage, failures and open findings for this project.', action: 'Open', run: () => onNavigate('release') },
    { icon: BarChart3, title: 'All projects', detail: 'Numbers and charts across every project: decisions, runs, pass rate, trends.', action: 'Open', run: () => onNavigate('dashboard') },
  ]
  return <>
    <div className="page-heading"><div><h2>Reports</h2><p>Reports for {active.name}. Everything is produced on this computer.</p></div></div>
    <ReportsPanel active={active} notify={notify} />
    <div className="page-heading"><div><h2>Other reports</h2></div></div>
    <div className="report-grid">{reports.map(report => {
      const Icon = report.icon
      return <section key={report.title} className="nb-card report-card">
        <span className="nb-stat-icon tone-blue"><Icon size={18} /></span>
        <h3>{report.title}</h3>
        <p>{report.detail}</p>
        <button className="primary-btn" onClick={report.run}>{report.action === 'Download' && <Download size={14} />}{report.action}</button>
      </section>
    })}</div>
  </>
}

export function PlannedPage({ code, title, onNavigate }: { code: 'OI' | 'RAG'; title: string; onNavigate: (screen: Screen) => void }) {
  const module = modules.find(item => item.code === code)
  const detail = code === 'RAG'
    ? 'Searches your past documents, decisions and test results on this computer so agents can reuse what you already know.'
    : module?.detail
  return <>
    <div className="page-heading"><div><h2>{title}</h2><p>Planned — not built yet.</p></div></div>
    <section className="panel planned-panel">
      <span className="nav-planned big">Planned</span>
      <h3>{title}</h3>
      <p>{detail}</p>
      <p className="muted-note">This part starts only after you approve its stage. Until then nothing here runs, and no data leaves this computer.</p>
      <button className="secondary-btn" onClick={() => onNavigate('start')}>Back to Dashboard</button>
    </section>
  </>
}
