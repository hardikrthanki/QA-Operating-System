import { useCallback, useEffect, useMemo, useState } from 'react'
import { Check, Download, FileText, FolderGit2, ShieldCheck, Sparkles, X } from 'lucide-react'
import { API, downloadFile, request } from '../lib/api'
import { useRunStop } from '../lib/runs'
import type { AnalysisItem, BusinessRule, Execution, Project, ProjectSummary, QualityReport, Requirement, TestCase, ValidationReport } from '../lib/types'
import { basisLabel, cx, owaspCategories, provenanceLabel, resultLabel, resultTone, scenarioTypeLabel, scenarioTypeLabels, sectionName, severityLabel, shortCaseId, statusLabel, time } from '../lib/ui'
import type { Screen } from './Shell'
import { QualityBadge, QualityReview } from './QualityReview'
import { ClampText, groupBy, LoadingPanel, NumberedList, PriorityBadge, TypeChips } from './Scan'
import { ValidationPanel } from './ValidationPanel'
import { RunMode } from './RunMode'
import type { RunCounts, RunStatus } from './RunMode'

const detailTabs = [
  { id: 'case', label: 'Run this test' },
  { id: 'details', label: 'Requirement & details' },
] as const

const resultChoices = [
  { value: 'PASS', label: 'Passed', tone: 'pass' },
  { value: 'FAIL', label: 'Failed', tone: 'fail' },
  { value: 'BLOCKED', label: 'Blocked', tone: 'blocked' },
  { value: 'SKIPPED', label: 'Skipped', tone: 'skipped' },
] as const

type DetailTab = typeof detailTabs[number]['id']

export function TestCases({ active, notify, mutate, onNavigate, summary, dataVersion }: {
  active: Project | null
  notify: (text: string, kind?: 'success' | 'error') => void
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  onNavigate: (screen: Screen) => void
  summary: ProjectSummary | null
  busy: boolean
  onRunQa: () => void
  dataVersion: number
}) {
  const [cases, setCases] = useState<TestCase[]>([])
  const [requirements, setRequirements] = useState<Requirement[]>([])
  const [rules, setRules] = useState<BusinessRule[]>([])
  const [runs, setRuns] = useState<Execution[]>([])
  const [report, setReport] = useState<ValidationReport | null>(null)
  const [selectedId, setSelectedId] = useState('')
  const [tab, setTab] = useState<DetailTab>('case')
  const [filter, setFilter] = useState('approved')
  const [typeFilter, setTypeFilter] = useState('all')
  const [priorityFilter, setPriorityFilter] = useState('all')
  const [runFilter, setRunFilter] = useState('all')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const [loading, setLoading] = useState(true)
  const [execEnvId, setExecEnvId] = useState('')
  const [execStatus, setExecStatus] = useState<'PASS' | 'FAIL' | 'BLOCKED' | 'SKIPPED'>('PASS')
  const [execNotes, setExecNotes] = useState('')
  const [runQueue, setRunQueue] = useState<TestCase[] | null>(null)
  const [autoScripts, setAutoScripts] = useState<Set<string>>(new Set())
  const [autoBusy, setAutoBusy] = useState(false)
  const [liveRunning, setLiveRunning] = useState(false)
  const liveStop = useRunStop(active?.id, 'live', `/projects/${active?.id}/live-run/stop`)
  const [view, setView] = useState<'list' | 'quality'>('list')
  const [quality, setQuality] = useState<QualityReport | null>(null)
  const [qualityFilter, setQualityFilter] = useState('all')
  const [showFilters, setShowFilters] = useState(false)
  const activeExtraFilters = (typeFilter !== 'all' ? 1 : 0) + (priorityFilter !== 'all' ? 1 : 0) + (qualityFilter !== 'all' ? 1 : 0)
  const pageSize = 8
  const qualityMap = useMemo(() => new Map((quality?.cases || []).map(item => [item.id, item])), [quality])
  const runnableEnvs = useMemo(() => active?.environments.filter(env => !env.is_read_only) || [], [active])

  const refresh = useCallback(async () => {
    if (!active) { setCases([]); setRequirements([]); setRules([]); setRuns([]); setReport(null); setLoading(false); return }
    setLoading(true)
    try {
      const [caseData, requirementData, ruleData, runData, validation] = await Promise.all([
        request<TestCase[]>(`/projects/${active.id}/test-cases?compact=true`),
        request<Requirement[]>(`/projects/${active.id}/requirements`),
        request<BusinessRule[]>(`/projects/${active.id}/business-rules`),
        request<Execution[]>(`/projects/${active.id}/executions`),
        request<ValidationReport>(`/projects/${active.id}/validation?brief=true`),
      ])
      setCases(caseData.filter(item => item.requirement_id))
      setRequirements(requirementData)
      setRules(ruleData)
      setRuns(runData)
      setReport(validation)
      setExecEnvId(current => runnableEnvs.some(env => env.id === current) ? current : runnableEnvs.find(env => env.name === 'QA')?.id || runnableEnvs[0]?.id || '')
      setSelectedId(current => caseData.some(item => item.id === current) ? current : caseData.find(item => item.requirement_id && item.approval_status === 'approved')?.id || caseData.find(item => item.requirement_id)?.id || '')
    } finally {
      setLoading(false)
    }
    request<QualityReport>(`/projects/${active.id}/quality`).then(setQuality).catch(() => setQuality(null))
    request<{ approval_status: string; payload: { test_case_id?: string } | null }[]>(`/projects/${active.id}/agent-findings?kind=automation`)
      .then(rows => setAutoScripts(new Set(rows.filter(row => row.approval_status === 'approved').map(row => row.payload?.test_case_id).filter((id): id is string => Boolean(id)))))
      .catch(() => setAutoScripts(new Set()))
  }, [active, runnableEnvs])

  useEffect(() => { refresh().catch(error => notify(error instanceof Error ? error.message : 'Could not load test cases', 'error')) }, [refresh, notify, dataVersion])

  const reqNumbers = useMemo(() => {
    const position = (ref?: string | null) => Number(/(?:Paragraph|Line|¶)\s*(\d+)/.exec(ref || '')?.[1] ?? Number.MAX_SAFE_INTEGER)
    const ordered = requirements.filter(item => item.approval_status !== 'rejected').sort((left, right) => position(left.page_ref) - position(right.page_ref) || (left.page_ref || '').localeCompare(right.page_ref || '') || left.id.localeCompare(right.id))
    return new Map(ordered.map((item, index) => [item.id, index + 1]))
  }, [requirements])
  const caseNumbers = useMemo(() => {
    const numbers = new Map<string, number>()
    for (const group of groupBy(cases.filter(item => item.approval_status !== 'rejected').sort((left, right) => (left.display_id || left.title).localeCompare(right.display_id || right.title)), item => item.requirement_id || item.id)) {
      group.items.forEach((item, index) => numbers.set(item.id, index + 1))
    }
    return numbers
  }, [cases])
  const reqLabel = (requirementId?: string | null) => requirementId && reqNumbers.has(requirementId) ? `REQ-${reqNumbers.get(requirementId)}` : 'REQ'
  const caseLabel = (item: TestCase) => `${reqNumbers.get(item.requirement_id || '') ?? '?'}.${caseNumbers.get(item.id) ?? '?'}`
  const visible = useMemo(() => cases
    .filter(item => (qualityFilter === 'all' || (qualityFilter.startsWith('issue:') ? qualityMap.get(item.id)?.issues.some(issue => issue.code === qualityFilter.slice(6)) : qualityMap.get(item.id)?.grade === qualityFilter)))
    .filter(item => (filter === 'all' || item.approval_status === filter) && (typeFilter === 'all' || item.scenario_type === typeFilter) && (priorityFilter === 'all' || (item.priority || 'P3') === priorityFilter) && (runFilter === 'all' ? true : runFilter === 'not_run' ? !item.last_execution_status : runFilter === 'failed_blocked' ? item.last_execution_status === 'FAIL' || item.last_execution_status === 'BLOCKED' : item.last_execution_status === runFilter) && `${item.display_id || ''} ${item.title} ${item.details?.trace?.requirement_text || ''} ${reqLabel(item.requirement_id)}`.toLowerCase().includes(query.toLowerCase()))
    .sort((left, right) => (reqNumbers.get(left.requirement_id || '') ?? Number.MAX_SAFE_INTEGER) - (reqNumbers.get(right.requirement_id || '') ?? Number.MAX_SAFE_INTEGER) || (caseNumbers.get(left.id) ?? 0) - (caseNumbers.get(right.id) ?? 0)), [cases, filter, typeFilter, priorityFilter, runFilter, query, reqNumbers, caseNumbers, qualityFilter, qualityMap])
  const groups = useMemo(() => groupBy(visible, item => item.requirement_id || item.id), [visible])
  const runCounts = useMemo(() => {
    const approved = cases.filter(item => item.approval_status === 'approved')
    return [
      { value: 'not_run', label: 'To run', tone: 'idle', count: approved.filter(item => !item.last_execution_status).length },
      { value: 'failed_blocked', label: 'Failed', tone: 'red', count: approved.filter(item => item.last_execution_status === 'FAIL' || item.last_execution_status === 'BLOCKED').length },
      { value: 'NOT_VERIFIED', label: 'Not verified', tone: 'amber', count: approved.filter(item => item.last_execution_status === 'NOT_VERIFIED').length },
      { value: 'SKIPPED', label: 'Skipped', tone: 'idle', count: approved.filter(item => item.last_execution_status === 'SKIPPED').length },
      { value: 'PASS', label: 'Passed', tone: 'green', count: approved.filter(item => item.last_execution_status === 'PASS').length },
      { value: 'all', label: 'All', tone: 'blue', count: approved.length },
    ].filter(item => item.count > 0 || ['not_run', 'failed_blocked', 'PASS', 'all'].includes(item.value) || runFilter === item.value)
  }, [cases, runFilter])
  const pagedGroups = groups.slice(page * pageSize, page * pageSize + pageSize)
  const pageItems = pagedGroups.flatMap(group => group.items)
  const selected = pageItems.find(item => item.id === selectedId) || pageItems[0] || null
  const requirement = requirements.find(item => item.id === selected?.requirement_id) || null
  const linkedRule = rules.find(item => item.id === selected?.rule_id) || rules.find(item => item.requirement_id === selected?.requirement_id) || null
  const related = selected?.details?.related || {}
  useEffect(() => {
    if (selected?.id && selected.id !== selectedId) setSelectedId(selected.id)
  }, [selected?.id, selectedId])
  useEffect(() => {
    if (!active || !selected?.id || selected.details?.related) return
    request<TestCase>(`/projects/${active.id}/test-cases/${selected.id}`).then(full => {
      setCases(current => current.map(item => item.id === full.id ? full : item))
    }).catch(error => notify(error instanceof Error ? error.message : 'Could not load test case details', 'error'))
  }, [active, selected?.id, selected?.details?.related, notify])

  async function buildDetails() {
    if (!active) return
    await mutate(() => request(`/projects/${active.id}/test-cases/enrich`, { method: 'POST' }), 'Detailed test cases were rebuilt with short numbered steps.', refresh)
  }
  async function rewriteCases() {
    if (!active || !window.confirm('Rewrite all test cases without a recorded result? They go back to Test design as pending review.')) return
    await mutate(() => request<{ rewritten: number; added: number; withdrawn: number; kept_with_results: number }>(`/projects/${active.id}/test-cases/rewrite`, { method: 'POST' }), 'Test cases rewritten. Review them on Test design.', refresh)
  }
  async function decide(approval_status: 'approved' | 'rejected') {
    if (!active || !selected) return
    await mutate(() => request<{ updated: number; skipped: number }>(`/projects/${active.id}/test-cases/bulk`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [selected.id], approval_status }) }), approval_status === 'approved' ? 'Test case approved.' : 'Test case rejected.', async result => {
      if (result.skipped) notify('Approve its requirement first, then approve this test case.', 'error')
      await refresh()
    })
  }
  function startRun() {
    const queue = visible.filter(item => item.approval_status === 'approved')
    if (!queue.length) { notify('No approved test cases match these filters. Change the filters first.', 'error'); return }
    if (!execEnvId) { notify('Add a test website in Settings first.', 'error'); return }
    setRunQueue(queue)
  }

  async function recordResult(item: TestCase, status: RunStatus, notes: string) {
    if (!active) throw new Error('Choose a project first.')
    await request<Execution>(`/projects/${active.id}/test-cases/${item.id}/manual-run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: execEnvId, status, notes }) })
    setCases(current => current.map(row => row.id === item.id ? { ...row, last_execution_status: status } : row))
  }

  async function closeRun(counts: RunCounts) {
    const total = counts.PASS + counts.FAIL + counts.BLOCKED + counts.SKIPPED
    setRunQueue(null)
    if (total > 0) await mutate(async () => undefined, `${total} result${total === 1 ? '' : 's'} saved.`, refresh)
  }

  const evidenceUrl = (id: string) => active ? `${API}/projects/${active.id}/evidence/${id}/file` : ''
  const shotUrl = (run: Execution) => {
    const shot = run.evidence.find(item => item.kind === 'screenshot')
    return shot && active ? evidenceUrl(shot.id) : null
  }
  const envName = (id?: string) => active?.environments.find(env => env.id === id)?.name || 'Unknown website'

  async function runAutomated() {
    if (!active || !selected) return
    setAutoBusy(true)
    try {
      await mutate(() => request<Execution>(`/projects/${active.id}/test-cases/${selected.id}/automation-run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: execEnvId }) }), 'Automated run finished. The result and screenshot are below.', refresh)
    } finally {
      setAutoBusy(false)
    }
  }

  async function runLiveQa() {
    if (!active || !selected || !execEnvId) return
    setAutoBusy(true)
    setLiveRunning(true)
    liveStop.reset()
    try {
      await mutate(() => request<Execution[]>(`/projects/${active.id}/live-run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: execEnvId, test_case_ids: [selected.id] }) }), 'Live QA run finished. Per-screen results and screenshots are below.', refresh)
    } finally {
      setAutoBusy(false)
      setLiveRunning(false)
    }
  }

  async function recordManualRun() {
    if (!active || !selected || !execEnvId) return
    await mutate(() => request<Execution>(`/projects/${active.id}/test-cases/${selected.id}/manual-run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: execEnvId, status: execStatus, notes: execNotes }) }), `Result saved as ${resultLabel(execStatus)}, with evidence that cannot be edited.`, async () => { setExecNotes(''); await refresh() })
  }
  const selectedRuns = useMemo(() => selected ? runs.filter(run => run.test_case_id === selected.id) : [], [runs, selected])
  async function exportExcel() {
    if (!active) return
    try { await downloadFile(`/projects/${active.id}/export.xlsx`, `${active.name}-scenarios-test-cases.xlsx`); notify('Excel export downloaded.') }
    catch (error) { notify(error instanceof Error ? error.message : 'Excel export failed', 'error') }
  }

  if (!active) return <div className="empty-state panel"><div className="empty-graphic"><FolderGit2 size={28} /></div><h3>Choose a project first</h3><p>Pick a project from the switcher at the top of the menu.</p><button className="primary-btn" title="Return to the Overview." onClick={() => onNavigate('start')}>Go to Overview</button></div>
  if (loading) return <LoadingPanel title="Loading test cases" detail="PIOS is gathering approved test cases and their results." />

  const steps = selected?.details?.steps || selected?.steps.map((action, index) => ({ number: index + 1, action, expected: selected.expected_result })) || []

  return <>
    <div className="page-heading">
      <div><h2>Run Tests</h2><p>Run approved test cases on a test website and record each result with its evidence.</p></div>
      <div className="heading-actions">{view === 'quality'
        ? <button className="secondary-btn" title="Return to the test list." onClick={() => setView('list')}>Back to tests</button>
        : <button className="link-btn" title="Check whether the generated test cases are right: scores, coverage, and a sample review." onClick={() => setView('quality')}><ShieldCheck size={14} />Quality review{quality && quality.summary.poor > 0 ? ` · ${quality.summary.poor} need work` : ''}</button>}{view === 'list' && <button className="primary-btn" title="Go through the test cases in this list one at a time. Press P, F, B or S to record each result." onClick={startRun} disabled={!execEnvId || !visible.some(item => item.approval_status === 'approved')}>Run mode ({visible.filter(item => item.approval_status === 'approved').length})</button>}<button className="secondary-btn" title="Download one Excel sheet with approved test cases and numbered steps." onClick={exportExcel}><Download size={14} />Export Excel</button></div>
    </div>
    {summary && summary.execution.total > 0 && (() => {
      const ex = summary.execution
      const done = ex.total - ex.not_run
      const pctDone = Math.round((done / ex.total) * 100)
      return <div className="run-progress-strip">
        <div className="run-progress-meta">
          <b>{done} of {ex.total} approved test cases run ({pctDone}%)</b>
          <span><i className="dot-green" />{ex.passed} passed</span>
          <span><i className="dot-red" />{ex.failed + ex.blocked} failed or blocked</span>
          {ex.not_verified > 0 && <span><i className="dot-amber" />{ex.not_verified} not verified</span>}
          {ex.skipped > 0 && <span><i className="dot-idle" />{ex.skipped} skipped</span>}
          <span><i className="dot-idle" />{ex.not_run} not run</span>
        </div>
        <div className="run-progress-track"><span style={{ width: `${pctDone}%` }} /></div>
        {ex.not_run > 0 && <button type="button" className="secondary-btn" onClick={() => { setView('list'); setFilter('approved'); setRunFilter('not_run'); setQualityFilter('all'); setPage(0); setTab('case') }}>Show {ex.not_run} not run</button>}
      </div>
    })()}
    {runQueue && <RunMode queue={runQueue} caseLabel={caseLabel} envName={runnableEnvs.find(env => env.id === execEnvId)?.name || 'your test website'} onRecord={recordResult} onClose={closeRun} />}
    {view === 'quality' ? <QualityReview active={active} report={quality} cases={cases} caseLabel={caseLabel} mutate={mutate} refresh={refresh}
      onOpenCase={id => { const item = cases.find(value => value.id === id); setFilter(item?.approval_status === 'approved' ? 'approved' : 'all'); setQualityFilter('all'); setTypeFilter('all'); setPriorityFilter('all'); setRunFilter('all'); setQuery(item?.display_id || ''); setPage(0); setSelectedId(id); setTab('case'); setView('list') }}
      onIssueFilter={code => { setQualityFilter(`issue:${code}`); setFilter('all'); setPage(0); setView('list') }} /> :
    <div className="testcase-layout">
      <section className="panel tc-list-panel">
        <div className="run-filter-slim" role="group" aria-label="Filter by result">
          {runCounts.map(item => <button key={item.value} type="button" className={cx('run-pill', `tone-${item.tone}`, runFilter === item.value && 'selected')} onClick={() => { setFilter('approved'); setRunFilter(item.value); setPage(0) }}><span>{item.label}</span><b>{item.count}</b></button>)}
        </div>
        <div className="scan-toolbar">
          <input aria-label="Search test cases" placeholder="Search ID, requirement, or title" value={query} onChange={event => { setQuery(event.target.value); setPage(0) }} />
          <button type="button" className={cx('secondary-btn', (showFilters || activeExtraFilters > 0) && 'is-active')} onClick={() => setShowFilters(open => !open)}>Filters{activeExtraFilters > 0 ? ` (${activeExtraFilters})` : ''}</button>
        </div>
        {showFilters && <div className="filters-drawer">
          <select aria-label="Test case testing type" value={typeFilter} onChange={event => { setTypeFilter(event.target.value); setPage(0) }}><option value="all">All testing types</option>{Object.entries(scenarioTypeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          <select aria-label="Test case priority" value={priorityFilter} onChange={event => { setPriorityFilter(event.target.value); setPage(0) }}><option value="all">All priorities</option><option value="P1">P1</option><option value="P2">P2</option><option value="P3">P3</option></select>
          <select aria-label="Quality grade" value={qualityFilter} onChange={event => { setQualityFilter(event.target.value); setPage(0) }}><option value="all">All quality</option><option value="poor">Poor (under 60)</option><option value="fair">Fair (60–84)</option><option value="good">Good (85+)</option>{quality?.issues.map(issue => <option key={issue.code} value={`issue:${issue.code}`}>Problem: {issue.label}</option>)}</select>
        </div>}
        <div className="testcase-list">{pagedGroups.length ? pagedGroups.map((group, groupIndex) => {
          const first = group.items[0]
          const section = sectionName(first?.details?.trace?.page_ref, first?.section)
          const previous = pagedGroups[groupIndex - 1]?.items[0]
          const newSection = groupIndex === 0 || sectionName(previous?.details?.trace?.page_ref, previous?.section) !== section
          const passed = group.items.filter(item => item.last_execution_status === 'PASS').length
          const failed = group.items.filter(item => item.last_execution_status === 'FAIL' || item.last_execution_status === 'BLOCKED').length
          return <div key={group.key} className="tc-block">
            {newSection && <div className="tc-section-title">{section}</div>}
            <section className="scan-case-group tc-group">
              <header>
                <div className="requirement-meta"><span className="req-number">{reqLabel(first?.requirement_id)}</span><PriorityBadge value={first?.priority} /><span className="tiny-tag">{first?.details?.trace?.page_ref || section}</span><span className="tc-count">{group.items.length} test case{group.items.length === 1 ? '' : 's'}{passed ? ` · ${passed} passed` : ''}{failed ? ` · ${failed} failed/blocked` : ''}</span></div>
                <ClampText text={first?.details?.trace?.requirement_text || first?.title || 'Requirement'} />
              </header>
              <ol className="tc-rows">{group.items.map(item => <li key={item.id}><button type="button" title={`Open test case ${caseLabel(item)}: ${item.display_id || item.title}`} className={cx('testcase-pick', selected?.id === item.id && 'active')} onClick={() => { setSelectedId(item.id); setTab('case') }}>
                <span className="tc-number">{caseLabel(item)}</span>
                <span className="tc-main"><b className="tc-title">{item.title}</b><small><span className={`type-dot type-${item.scenario_type}`} />{scenarioTypeLabel(item.scenario_type)} · {item.step_count ?? item.details?.steps?.length ?? item.steps.length} steps · {shortCaseId(item.display_id, item.title)}</small></span>
                <span className="tc-status">{qualityMap.get(item.id)?.grade === 'poor' && <span className="state-chip state-poor" title="The quality check found problems in this test case. See the Quality tab.">Needs work</span>}{item.approval_status !== 'approved' && <span className="state-chip state-pending">{statusLabel(item.approval_status)}</span>}<span className={cx('status-badge', resultTone(item.last_execution_status))}>{resultLabel(item.last_execution_status)}</span></span>
              </button></li>)}</ol>
            </section>
          </div>
        }) : <div className="empty-inline">{cases.some(item => item.approval_status === 'approved')
          ? <>No test cases match these filters. Choose <b>All approved</b> above, or clear the search.</>
          : <>Nothing to run yet. Approve test cases on <button type="button" className="link-btn" onClick={() => onNavigate('scenarios')}>Test design</button> first; approved ones appear here.</>}</div>}</div>
        <div className="pager"><span>{groups.length} requirements · {visible.length} test cases</span><div className="editor-actions"><button className="secondary-btn" title={page === 0 ? 'You are already on the first page.' : 'Show the previous requirements.'} disabled={page === 0} onClick={() => setPage(current => current - 1)}>Previous page</button><button className="secondary-btn" title={(page + 1) * pageSize >= groups.length ? 'You are already on the last page.' : 'Show the next requirements.'} disabled={(page + 1) * pageSize >= groups.length} onClick={() => setPage(current => current + 1)}>Next page</button></div></div>
      </section>
      <section className="panel tc-detail-panel">
        {selected ? <>
          <div className="case-head">
            <div className="case-head-copy">
              <small>{reqLabel(selected.requirement_id)} · {scenarioTypeLabel(selected.scenario_type)} · {shortCaseId(selected.display_id, selected.title)}</small>
              <h3 className="tc-title" title={selected.display_id || selected.title}>{selected.title}</h3>
            </div>
            <span className={cx('status-badge big', resultTone(selected.last_execution_status))}>{resultLabel(selected.last_execution_status)}</span>
          </div>
          <div className="detail-tabs" role="tablist" aria-label="Test case details">{detailTabs.map(item => <button type="button" role="tab" aria-selected={tab === item.id} key={item.id} className={cx(tab === item.id && 'active')} onClick={() => setTab(item.id)}>{item.label}{item.id === 'case' && selectedRuns.length > 0 ? ` (${selectedRuns.length})` : ''}</button>)}</div>
          {tab === 'case' && <div className="profile-details case-sheet">
            {selected.approval_status === 'pending' && <div className="editor-actions"><button className="approve-btn" title="Approve this test case so it can be exported and run." onClick={() => decide('approved')}><Check size={13} />Approve</button><button className="reject-btn" title="Reject this test case; it will be left out of export and runs." onClick={() => decide('rejected')}><X size={13} />Reject</button></div>}
            {steps.length ? <ol className="step-list premium-steps">{steps.map(step => <li key={step.number}><span className="step-num">{step.number}</span><div className="step-body"><p>{step.action}</p><small><span>Expected:</span> {step.expected}</small></div></li>)}</ol> : <div className="empty-inline">Loading the numbered steps.</div>}
            <details className="case-setup">
              <summary>Setup, preconditions &amp; test data</summary>
              <div className="case-setup-body">
                <div className="profile-facts">
                  <div><span>Expected result</span><b>{selected.expected_result}</b></div>
                  <div><span>Business rule</span><b>{linkedRule?.rule_text || 'Linked after document review'}</b></div>
                  {owaspCategories[selected.scenario_type] && <div><span>OWASP Top 10</span><b>{selected.details?.security?.owasp || owaspCategories[selected.scenario_type]}</b></div>}
                </div>
                <h4>Preconditions</h4>
                <NumberedList items={selected.details?.preconditions || []} empty="None." />
                <h4>Test data</h4>
                <NumberedList items={selected.details?.test_data || []} empty="None." />
              </div>
            </details>
          </div>}
          {tab === 'case' && selected.approval_status === 'approved' && <div className="profile-details tc-record">
            {Boolean((selected.details as Record<string, unknown> | undefined)?.live) && (() => {
              const live = (selected.details as { live?: { mode?: string; record_prefix?: string; steps?: unknown[] } }).live
              return <div className="auto-run">
                <div><b>Live QA plan is ready ({live?.steps?.length || 0} screen{(live?.steps?.length || 0) === 1 ? '' : 's'})</b><small>Mode: {live?.mode === 'full' ? 'Full' : 'Read-only'} · Prefix: <b>{live?.record_prefix || 'QA-TEST'}</b> · Runs against {runnableEnvs.find(env => env.id === execEnvId)?.name || 'the selected test website'} and saves screenshots below.</small></div>
                <div className="heading-actions">
                  <button type="button" className="primary-btn" disabled={autoBusy || !execEnvId || selected.approval_status !== 'approved'} onClick={runLiveQa}>{autoBusy ? 'Running…' : 'Run Live QA'}</button>
                  {liveRunning && <button type="button" className="reject-btn" disabled={liveStop.phase === 'stopping'} title="Stops after the current step, so no save is cut off half-way." onClick={() => { void liveStop.stop() }}>{liveStop.phase === 'stopping' ? 'Stopping…' : 'Stop'}</button>}
                </div>
                {liveStop.phase !== 'idle' && <small className="quiet-note" role="status" style={{ gridColumn: '1 / -1' }}>{liveStop.message}</small>}
              </div>
            })()}
            {autoScripts.has(selected.id) && <div className="auto-run">
              <div><b>Automated script is approved</b><small>PIOS runs the Playwright script on {runnableEnvs.find(env => env.id === execEnvId)?.name || 'the selected test website'}, then records Passed or Failed with a screenshot. Nothing is recorded until it finishes.</small></div>
              <button type="button" className="primary-btn" disabled={autoBusy || !execEnvId || selected.approval_status !== 'approved'} onClick={runAutomated}>{autoBusy ? 'Running…' : 'Run automated'}</button>
            </div>}
            <h4>Result</h4>
            <div className="result-choices" role="radiogroup" aria-label="Result">
              {resultChoices.map(choice => <button key={choice.value} type="button" role="radio" aria-checked={execStatus === choice.value} className={cx('result-choice', `tone-${choice.tone}`, execStatus === choice.value && 'selected')} onClick={() => setExecStatus(choice.value)}>{choice.label}</button>)}
            </div>
            <div className="editor-form">
              <label>Test website<select value={execEnvId} onChange={event => setExecEnvId(event.target.value)}>{runnableEnvs.length ? runnableEnvs.map(env => <option key={env.id} value={env.id}>{env.name}</option>) : <option value="">Add a test website in Settings first</option>}</select></label>
              <label>Note {execStatus === 'FAIL' || execStatus === 'BLOCKED' ? '(required: what went wrong)' : '(optional)'}<textarea rows={3} value={execNotes} onChange={event => setExecNotes(event.target.value)} placeholder="What you saw, the build or version tested, or why it failed or was blocked" /></label>
              <p className="quiet-status">Production websites stay blocked.</p>
              <div className="editor-actions"><button type="button" className="primary-btn" disabled={selected.approval_status !== 'approved' || !execEnvId || ((execStatus === 'FAIL' || execStatus === 'BLOCKED') && !execNotes.trim())} onClick={recordManualRun}>Save result: {resultLabel(execStatus)}</button></div>
            </div>
            {selectedRuns.length > 0 && <h4>Earlier results ({selectedRuns.length})</h4>}
            {selectedRuns.length > 0 && <div className="run-history">{selectedRuns.map(run => <div className="run-history-item" key={run.id}>
              <div className={cx('run-status', run.status.toLowerCase())} title={resultLabel(run.status)} aria-label={resultLabel(run.status)}>{run.status === 'PASS' ? <Check size={13} /> : run.status === 'FAIL' ? <X size={13} /> : '!'}</div>
              <div className="run-history-copy">
                <b>{resultLabel(run.status)} · {run.executed_at ? time(run.executed_at) : 'Time not recorded'}</b>
                <small>On {envName(run.environment_id)} · Source: {selected.details?.trace?.page_ref || requirement?.page_ref || 'not linked to a document section'}</small>
                {shotUrl(run) && <a href={shotUrl(run) ?? undefined} target="_blank" rel="noreferrer" title="Open the screenshot taken during this run"><img className="run-shot" src={shotUrl(run) ?? undefined} alt={`Screenshot from the ${resultLabel(run.status)} run`} /></a>}
                {run.evidence.length > 0 && <small className="evidence-links">Evidence: {run.evidence.map((item, index) => <a key={item.id} href={evidenceUrl(item.id)} target="_blank" rel="noreferrer" title={`SHA-256 ${item.content_sha256}`}>{item.kind === 'screenshot' ? 'Screenshot' : item.kind === 'log' ? 'Log' : item.kind.replaceAll('_', ' ')}{index < run.evidence.length - 1 ? ',' : ''}</a>)}</small>}
                {run.logs && <details className="run-logs"><summary>Run log</summary><pre>{run.logs}</pre></details>}
              </div>
            </div>)}</div>}
          </div>}
          {tab === 'details' && <div className="profile-details">{requirement ? <>
            <p className="case-rule">{requirement.rule_text}</p>
            <TypeChips types={requirement.applicable_types} />
            <div className="profile-facts">
              <div><span>Requirement status</span><b>{statusLabel(requirement.approval_status)}</b></div>
              <div><span>Provenance</span><b>{provenanceLabel(requirement.provenance)}</b></div>
              <div><span>Actors</span><b>{requirement.actors.length ? requirement.actors.join(', ') : 'Not identified'}</b></div>
              <div><span>Source reference</span><b>{requirement.page_ref || selected.details?.trace?.page_ref || 'Not linked'}</b></div>
              <div><span>Business rule</span><b>{linkedRule?.rule_text || 'Not linked yet'}</b></div>
              <div><span>Priority</span><b>{requirement.priority || selected.priority || 'P3'}</b></div>
              <div><span>This test case</span><b>{scenarioTypeLabel(selected.scenario_type)} · {statusLabel(selected.approval_status)}</b></div>
            </div>
          </> : <p>This test case is not linked to a requirement.</p>}
            <h4>Quality</h4>
            <QualityTab quality={qualityMap.get(selected.id)} loaded={!!quality} />
            <h4>Related findings</h4>
            <RelatedTab related={related} empty="No related findings were linked to this test case." />
          </div>}
        </> : <div className="empty-inline empty-centered">Select a test case to see its numbered details.</div>}
      </section>
    </div>}
    <details className="quiet-tools"><summary>Re-check data or rebuild details</summary><ValidationPanel report={report} /><div className="editor-actions" style={{ padding: '0 16px 12px' }}><button className="secondary-btn" title="Rebuild short numbered steps, preconditions, and test data for the current cases." onClick={buildDetails}><Sparkles size={14} />Rebuild details</button><button className="secondary-btn" title="Rewrite every test case without a recorded result in the current style. They go back to Test design for review." onClick={rewriteCases}>Rewrite test cases</button></div></details>
    <div className="step-nav">
      <button className="secondary-btn" title="Return to the draft test cases." onClick={() => onNavigate('scenarios')}>Back to test design</button>
    </div>
  </>
}

function QualityTab({ quality, loaded }: { quality?: { score: number; grade: string; issues: { code: string; severity: string; label: string; message: string }[] }; loaded: boolean }) {
  if (!quality) return <div className="empty-inline">{loaded ? 'This test case has no quality score.' : 'Checking quality…'}</div>
  return <div className="profile-details">
    <div className="q-score-head"><QualityBadge score={quality.score} grade={quality.grade} /><div><b>{quality.grade === 'good' ? 'Good' : quality.grade === 'fair' ? 'Fair' : 'Poor'}: {quality.score} of 100</b><p className="muted-note">PIOS starts at 100 and subtracts points for each problem: 30 for high, 12 for medium, 4 for low.</p></div></div>
    {quality.issues.length ? <ul className="q-issue-list">{quality.issues.map(issue => <li key={issue.code} className={`sev-${issue.severity}`}><span className={cx('status-badge', issue.severity === 'high' ? 'danger' : issue.severity === 'medium' ? 'warning' : 'muted')}>{severityLabel(issue.severity)}</span><div><b>{issue.label}</b><p>{issue.message}</p></div></li>)}</ul> : <div className="empty-inline">No problems found: the steps are specific, each has an expected result, and the case links back to the document.</div>}
  </div>
}

const relatedLabels: Record<string, string> = {
  understanding: 'Journey',
  business_rules: 'Business rules',
  dependencies: 'Dependencies',
  risks: 'Risks',
  questions: 'Open questions',
  gaps: 'Gaps',
  assumptions: 'Assumptions',
}

function RelatedTab({ related, empty }: { related: Record<string, AnalysisItem[]>; empty: string }) {
  const groups = Object.entries(related).filter(([, items]) => items.length)
  if (!groups.length) return <div className="empty-inline">{empty}</div>
  return <div className="profile-details">{groups.map(([name, items]) => <section className="related-group" key={name}><h4>{relatedLabels[name] || name}</h4><div className="analysis-list">{items.map((item, index) => <article className="analysis-card" key={`${name}-${item.title}-${index}`}><span className="item-number">{index + 1}</span><div className="analysis-card-heading"><h4>{item.title}</h4><span className={`analysis-basis ${item.basis}`}>{basisLabel(item.basis)}</span></div><ClampText text={item.description} lines={3} />{item.source_refs.length > 0 && <div className="analysis-refs">{item.source_refs.map(ref => <span className="tiny-tag" key={ref}><FileText size={11} />{ref}</span>)}</div>}</article>)}</div></section>)}</div>
}
