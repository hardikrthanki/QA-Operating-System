import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowLeft, CalendarClock, Eye, EyeOff, Play, Plus, RefreshCw, ShieldAlert, Square, Users } from 'lucide-react'
import { request } from '../lib/api'
import type { CredentialStatus, Project } from '../lib/types'
import { cx, resultLabel, resultTone } from '../lib/ui'
import { FlowReport } from './flows/FlowReport'
import { NewFlowWizard } from './flows/NewFlowWizard'
import { OPEN_PLAN_KEY, type FlowSchedule, type PlanSummary, type RunReport } from './flows/types'

type View = 'new' | 'flows' | 'results'
type ResultFilter = 'all' | 'PASS' | 'FAIL' | 'open'

function runTitle(run: RunReport) {
  return run.kind === 'suite' ? `${run.trigger === 'schedule' ? 'Scheduled run' : 'Multi-user run'} (${run.plans_completed}/${run.plans_requested})` : run.plan_title || 'Flow run'
}

function ago(iso?: string) {
  if (!iso) return ''
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)} h ago`
  return new Date(iso).toLocaleDateString()
}

function matchesFilter(run: RunReport, filter: ResultFilter) {
  if (filter === 'all') return true
  if (filter === 'open') return run.result !== 'PASS' && run.result !== 'FAIL'
  return run.result === filter
}

export function EndToEndFlows({
  project,
  notify,
  onOpenSetup,
}: {
  project: Project
  notify: (text: string, kind?: 'success' | 'error') => void
  onOpenSetup: () => void
}) {
  const envs = useMemo(() => project.environments.filter(env => env.is_allowlisted && !env.is_read_only && env.base_url), [project.environments])
  const [view, setView] = useState<View>('flows')
  const [plans, setPlans] = useState<PlanSummary[]>([])
  const [runs, setRuns] = useState<RunReport[]>([])
  const [credentials, setCredentials] = useState<string[]>([])
  const [activeRun, setActiveRun] = useState<RunReport | null>(null)
  const [openPlanId, setOpenPlanId] = useState<string | null>(null)
  const [wizardKey, setWizardKey] = useState(0)
  const [loading, setLoading] = useState(false)

  const [suiteIds, setSuiteIds] = useState<string[]>([])
  const [suiteEnv, setSuiteEnv] = useState(envs[0]?.id || '')
  const [suiteRecord, setSuiteRecord] = useState('')
  const [suiteUsability, setSuiteUsability] = useState(true)
  const [suiteRunning, setSuiteRunning] = useState(false)
  const [schedule, setSchedule] = useState<FlowSchedule | null>(null)
  const [scheduleIds, setScheduleIds] = useState<string[]>([])
  const [scheduleEnv, setScheduleEnv] = useState('')
  const [scheduleHours, setScheduleHours] = useState(24)
  const [showHiddenPlans, setShowHiddenPlans] = useState(false)
  const [runningPlanId, setRunningPlanId] = useState<string | null>(null)
  const [resultFilter, setResultFilter] = useState<ResultFilter>('all')
  const [latestOnly, setLatestOnly] = useState(true)
  const [showHiddenRuns, setShowHiddenRuns] = useState(false)

  useEffect(() => { if (!envs.some(env => env.id === suiteEnv)) setSuiteEnv(envs[0]?.id || '') }, [envs, suiteEnv])

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [planList, runList, creds, sched] = await Promise.all([
        request<PlanSummary[]>(`/projects/${project.id}/scenario-plans`),
        request<RunReport[]>(`/projects/${project.id}/scenario-plans/runs`),
        request<CredentialStatus>(`/projects/${project.id}/credentials`).catch(() => null),
        request<FlowSchedule>(`/projects/${project.id}/scenario-plans/schedule`).catch(() => null),
      ])
      setSchedule(sched)
      if (sched) { setScheduleIds(sched.plan_ids); setScheduleEnv(sched.environment_id || ''); setScheduleHours(sched.every_hours) }
      setPlans(planList.filter(plan => !plan.invalid))
      setRuns(runList)
      setCredentials(creds?.credential_names || [])
      setActiveRun(current => (current && runList.find(run => run.run_id === current.run_id)) ?? runList.find(run => !run.hidden) ?? null)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not load end-to-end flows', 'error')
    } finally {
      setLoading(false)
    }
  }, [project.id, notify])

  useEffect(() => { void loadAll() }, [loadAll])

  useEffect(() => {
    const planId = sessionStorage.getItem(OPEN_PLAN_KEY)
    if (!planId) return
    sessionStorage.removeItem(OPEN_PLAN_KEY)
    openPlan(planId)
  }, [])

  function openPlan(planId: string | null) {
    setOpenPlanId(planId)
    setWizardKey(key => key + 1)
    setView('new')
  }

  function showReport(report: RunReport) {
    setActiveRun(report)
    setView('results')
    notify(`Run finished: ${resultLabel(report.result)}`, report.result === 'PASS' ? 'success' : 'error')
    void loadAll()
  }

  async function generateFromProject() {
    try {
      const res = await request<{ created: PlanSummary[]; skipped: number }>(`/projects/${project.id}/scenario-plans/generate-from-project`, { method: 'POST' })
      notify(`Created ${res.created.length} draft flow(s) from approved test cases. Open each one to review and approve it.`)
      await loadAll()
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not create flows from the project', 'error')
    }
  }

  const suiteEnvironment = envs.find(env => env.id === suiteEnv)
  const suiteWrites = plans.some(plan => suiteIds.includes(plan.id) && plan.writes_data)
  const suiteBlocked = !suiteEnvironment || suiteIds.length === 0 || (suiteWrites && !suiteEnvironment.allows_test_writes)

  async function runSuite() {
    setSuiteRunning(true)
    try {
      const report = await request<RunReport>(`/projects/${project.id}/scenario-plans/run-suite`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ environment_id: suiteEnv, plan_ids: suiteIds, shared_record_name: suiteRecord.trim() || null, review_usability: suiteUsability }),
      })
      showReport(report)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Run failed', 'error')
    } finally {
      setSuiteRunning(false)
    }
  }

  const shownPlans = plans.filter(plan => showHiddenPlans || !plan.hidden)
  const hiddenPlanCount = plans.filter(plan => plan.hidden).length
  const approved = plans.filter(plan => plan.status === 'approved' && !plan.hidden)
  const schedulable = approved.filter(plan => !plan.writes_data)

  async function runPlan(plan: PlanSummary) {
    const env = envs[0]
    if (!env) { onOpenSetup(); return }
    setRunningPlanId(plan.id)
    notify(`Running “${plan.title}” on ${env.name}. This takes about a minute.`)
    try {
      const report = await request<RunReport>(`/projects/${project.id}/scenario-plans/${plan.id}/run`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ environment_id: env.id, review_usability: true }),
      })
      showReport(report)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Run failed', 'error')
    } finally {
      setRunningPlanId(null)
    }
  }

  async function hidePlan(plan: PlanSummary, hidden: boolean) {
    try {
      await request(`/projects/${project.id}/scenario-plans/${plan.id}/hide`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hidden }),
      })
      setPlans(list => list.map(item => item.id === plan.id ? { ...item, hidden } : item))
      setSuiteIds(ids => ids.filter(id => id !== plan.id))
      notify(hidden ? 'Flow hidden. Its runs and evidence are kept; “Show hidden” brings it back.' : 'Flow shown again.')
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not change the flow', 'error')
    }
  }

  async function hideRuns(ids: string[], hidden: boolean) {
    if (!ids.length) return
    try {
      await request(`/projects/${project.id}/scenario-plans/runs/hide`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_ids: ids, hidden }),
      })
      setRuns(list => list.map(run => ids.includes(run.run_id) ? { ...run, hidden } : run))
      setActiveRun(current => current && ids.includes(current.run_id) ? { ...current, hidden } : current)
      notify(hidden ? `${ids.length} run(s) hidden. Reports and screenshots are kept.` : `${ids.length} run(s) shown again.`)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not change the runs', 'error')
    }
  }

  const visibleRuns = runs.filter(run => showHiddenRuns || !run.hidden)
  const latestIds = new Set<string>()
  const seenFlows = new Set<string>()
  for (const run of visibleRuns) {
    const key = run.kind === 'suite' ? run.run_id : run.plan_id || run.run_id
    if (!seenFlows.has(key)) { seenFlows.add(key); latestIds.add(run.run_id) }
  }
  const olderIds = visibleRuns.filter(run => !run.hidden && !latestIds.has(run.run_id)).map(run => run.run_id)
  const listedRuns = visibleRuns.filter(run => (!latestOnly || latestIds.has(run.run_id)) && matchesFilter(run, resultFilter))
  const hiddenRunCount = runs.filter(run => run.hidden).length
  const filterCounts: Record<ResultFilter, number> = {
    all: visibleRuns.filter(run => !latestOnly || latestIds.has(run.run_id)).length,
    PASS: 0, FAIL: 0, open: 0,
  }
  for (const run of visibleRuns) {
    if (latestOnly && !latestIds.has(run.run_id)) continue
    if (run.result === 'PASS') filterCounts.PASS += 1
    else if (run.result === 'FAIL') filterCounts.FAIL += 1
    else filterCounts.open += 1
  }

  async function saveSchedule(enabled: boolean) {
    try {
      const saved = await request<FlowSchedule>(`/projects/${project.id}/scenario-plans/schedule`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled, environment_id: scheduleEnv || envs[0]?.id || null, plan_ids: scheduleIds,
          every_hours: scheduleHours, review_usability: true }),
      })
      setSchedule(saved)
      notify(enabled ? `Scheduled: ${scheduleIds.length} flow(s) every ${scheduleHours} h while PIOS is running.` : 'Schedule turned off.')
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not save the schedule', 'error')
    }
  }

  return <div className="page-stack">
    <div className="page-head">
      <div>
        <h1>End-to-End Flows</h1>
        <p className="nb-purpose">Describe a task in plain language, review the steps and checks PIOS proposes, then run it safely on your QA website.</p>
      </div>
      <div className="flow-tabs" role="tablist">
        {view === 'new' ? (
          <button className="btn btn-ghost" onClick={() => setView('flows')}><ArrowLeft size={15} /> Back to flows</button>
        ) : <>
          <button role="tab" className={cx('btn', view === 'flows' ? 'btn-primary' : 'btn-ghost')} onClick={() => setView('flows')}>Flows ({plans.length - hiddenPlanCount})</button>
          <button role="tab" className={cx('btn', view === 'results' ? 'btn-primary' : 'btn-ghost')} onClick={() => setView('results')}>Results ({runs.length - hiddenRunCount})</button>
          <button className="btn btn-primary" onClick={() => openPlan(null)}><Plus size={15} /> New flow</button>
        </>}
      </div>
    </div>

    {envs.length === 0 && <div className="empty-box">
      <ShieldAlert size={18} />
      <div><strong>No test website yet.</strong> In Settings, add your QA or UAT URL and allow it. Production and read-only environments are never used.</div>
      <button className="btn btn-primary btn-sm" onClick={onOpenSetup}>Open Settings</button>
    </div>}

    {view === 'new' && <NewFlowWizard key={wizardKey} project={project} envs={envs} credentials={credentials} openPlanId={openPlanId}
      notify={notify} onOpenSetup={onOpenSetup} onChanged={() => void loadAll()} onRunFinished={showReport} />}

    {view === 'flows' && <div className="card">
      <div className="flow-card-head">
        <div><h2>Saved flows</h2><p className="muted">{approved.length} approved, ready to run on {envs[0]?.name || 'your test website'}. Drafts need review first.</p></div>
        <div className="head-actions">
          {hiddenPlanCount > 0 && <label className="flow-toggle"><input type="checkbox" checked={showHiddenPlans} onChange={e => setShowHiddenPlans(e.target.checked)} /><span>Show hidden ({hiddenPlanCount})</span></label>}
          <button className="btn btn-ghost btn-sm" onClick={() => void generateFromProject()}>Create from approved test cases</button>
          <button className="btn btn-ghost btn-sm" onClick={() => void loadAll()} disabled={loading}><RefreshCw size={14} /> Refresh</button>
        </div>
      </div>
      {shownPlans.length === 0 ? <div className="empty-box">
        <div><strong>No flows yet.</strong> Create a flow by describing a task, recording it in a browser, or picking a test case.</div>
        <button className="btn btn-primary btn-sm" onClick={() => openPlan(null)}><Plus size={14} /> New flow</button>
      </div> : <div className="flow-plan-list">
        {shownPlans.map(plan => {
          const last = plan.last_run
          const ready = plan.status === 'approved' && !plan.hidden
          return <div key={plan.id} className={cx('flow-plan-row', plan.hidden && 'is-hidden')}>
            <div className="flow-plan-main">
              <button className="flow-plan-title" onClick={() => openPlan(plan.id)}>{plan.title}</button>
              <small className="muted">
                <span className={cx('badge', plan.status === 'approved' ? 'success' : 'warning')}>{plan.status === 'approved' ? 'Approved' : 'Draft'}</span>
                {' '}{plan.steps} screen(s) · {plan.writes_data ? 'saves QA-TEST data' : 'read-only'}
                {plan.login_role ? ` · signs in as ${plan.login_role}` : plan.demo_account ? ` · demo ${plan.demo_account}` : ''}
                {plan.open_items.length > 0 && ` · ${plan.open_items.length} question(s) to answer`}
                {plan.hidden && ' · hidden'}</small>
            </div>
            <div className="flow-plan-last">
              {last ? <button className="flow-plan-last-btn" title="Open this report" onClick={() => {
                const run = runs.find(item => item.run_id === last.run_id)
                if (run) { setActiveRun(run); setView('results') }
              }}>
                <span className={cx('badge', resultTone(last.result))}>{resultLabel(last.result)}</span>
                <small className="muted">{ago(last.finished_at)}</small>
              </button> : <small className="muted">Never run</small>}
            </div>
            <div className="flow-plan-actions">
              {ready && <button className="btn btn-primary btn-sm" disabled={runningPlanId !== null || suiteRunning || !envs.length}
                title={envs[0] ? `Run on ${envs[0].name} with a usability review` : 'Add a test website in Settings first'}
                onClick={() => void runPlan(plan)}><Play size={13} /> {runningPlanId === plan.id ? 'Running…' : 'Run'}</button>}
              {runningPlanId === plan.id && <button className="btn btn-danger btn-sm" onClick={() => void request(`/projects/${project.id}/live-run/stop`, { method: 'POST' }).then(() => notify('Stop requested.'))}><Square size={13} /> Stop</button>}
              <button className="btn btn-ghost btn-sm" onClick={() => openPlan(plan.id)}>{plan.status === 'approved' ? 'Open' : 'Review'}</button>
              <button className="btn btn-ghost btn-sm" title={plan.hidden ? 'Show this flow again' : 'Hide from this list; nothing is deleted'}
                onClick={() => void hidePlan(plan, !plan.hidden)}>{plan.hidden ? <><Eye size={13} /> Show</> : <><EyeOff size={13} /> Hide</>}</button>
            </div>
          </div>
        })}
      </div>}
      {approved.length > 1 && <details className="flow-more">
        <summary><Users size={15} /> Run several users in order <small className="muted">· one flow per user, sharing one QA-TEST record</small></summary>
        <small className="muted">Tick the flows in the order they should run. They run one after another and share one QA-TEST record name for hand-offs.</small>
        <div className="flow-schedule-pick">
          {approved.map(plan => <label key={plan.id} className="flow-toggle">
            <input type="checkbox" checked={suiteIds.includes(plan.id)}
              onChange={() => setSuiteIds(ids => ids.includes(plan.id) ? ids.filter(id => id !== plan.id) : [...ids, plan.id])} />
            <span>{suiteIds.includes(plan.id) ? `${suiteIds.indexOf(plan.id) + 1}. ` : ''}{plan.title}</span>
          </label>)}
        </div>
        <div className="form-grid">
          <label className="field"><span>Test website</span>
            <select value={suiteEnv} onChange={e => setSuiteEnv(e.target.value)}>{envs.map(env => <option key={env.id} value={env.id}>{env.name} — {env.base_url}</option>)}</select></label>
          <label className="field"><span>Shared record name (optional, starts with QA-TEST)</span>
            <input value={suiteRecord} onChange={e => setSuiteRecord(e.target.value)} placeholder="QA-TEST-…" /></label>
        </div>
        <label className="flow-toggle"><input type="checkbox" checked={suiteUsability} onChange={e => setSuiteUsability(e.target.checked)} /><span>Also review usability</span></label>
        {suiteWrites && suiteEnvironment && !suiteEnvironment.allows_test_writes && <p className="flow-warn-text">A selected flow saves data, and {suiteEnvironment.name} is not marked “May create QA-TEST records” in Settings.</p>}
        <div className="flow-actions"><span />
          <div className="head-actions">
            {suiteRunning && <button className="btn btn-danger btn-sm" onClick={() => void request(`/projects/${project.id}/live-run/stop`, { method: 'POST' }).then(() => notify('Stop requested.'))}><Square size={13} /> Stop</button>}
            <button className="btn btn-primary" disabled={suiteRunning || suiteBlocked || runningPlanId !== null} onClick={() => void runSuite()}><Play size={14} /> {suiteRunning ? 'Running…' : `Run ${suiteIds.length} flow(s)`}</button>
          </div>
        </div>
      </details>}
      {approved.length > 0 && <details className="flow-more" open={Boolean(schedule?.enabled)}>
        <summary><CalendarClock size={15} /> Re-run automatically <small className="muted">· {schedule?.enabled ? `on, every ${schedule.every_hours} h` : 'off'}</small></summary>
        <small className="muted">Approved read-only flows re-run every few hours while PIOS is running, and each result is compared with the last run. Flows that save data are never scheduled.</small>
        {schedulable.length === 0 ? <p className="muted">No approved read-only flows yet.</p> : <div className="flow-schedule-pick">
          {schedulable.map(plan => <label key={plan.id} className="flow-toggle">
            <input type="checkbox" checked={scheduleIds.includes(plan.id)}
              onChange={() => setScheduleIds(ids => ids.includes(plan.id) ? ids.filter(id => id !== plan.id) : [...ids, plan.id])} />
            <span>{plan.title}</span>
          </label>)}
        </div>}
        <div className="form-grid">
          <label className="field"><span>Test website</span>
            <select value={scheduleEnv || envs[0]?.id || ''} onChange={e => setScheduleEnv(e.target.value)}>{envs.map(env => <option key={env.id} value={env.id}>{env.name} — {env.base_url}</option>)}</select></label>
          <label className="field"><span>Every (hours)</span>
            <input type="number" min={1} max={168} value={scheduleHours} onChange={e => setScheduleHours(Math.max(1, Math.min(168, Number(e.target.value) || 24)))} /></label>
        </div>
        {schedule?.enabled && <small className="muted">On · next run {schedule.next_run_at ? new Date(schedule.next_run_at).toLocaleString() : 'soon'}
          {schedule.last_run_at ? ` · last run ${new Date(schedule.last_run_at).toLocaleString()}: ${schedule.last_error ? `not run (${schedule.last_error})` : resultLabel(schedule.last_result || '')}` : ''}</small>}
        <div className="flow-actions"><span />
          <div className="head-actions">
            {schedule?.enabled && <button className="btn btn-ghost" onClick={() => void saveSchedule(false)}>Turn off</button>}
            <button className="btn btn-primary" disabled={scheduleIds.length === 0} onClick={() => void saveSchedule(true)}>{schedule?.enabled ? 'Update schedule' : 'Turn on'}</button>
          </div>
        </div>
      </details>}
    </div>}

    {view === 'results' && (runs.length === 0 ? <div className="card"><div className="empty-box">No runs yet. Approve a flow and press <strong>Run</strong> in Saved flows.</div></div>
      : <div className="flow-results">
        <div className="card flow-results-list">
          <div className="flow-results-tools">
            <div className="flow-chips" role="group" aria-label="Filter by result">
              {([['all', 'All'], ['FAIL', 'Failed'], ['open', 'Not verified'], ['PASS', 'Passed']] as Array<[ResultFilter, string]>).map(([key, label]) => (
                <button key={key} className={cx('flow-chip', resultFilter === key && 'active')} onClick={() => setResultFilter(key)}>{label} <small>{filterCounts[key]}</small></button>))}
            </div>
            <label className="flow-toggle"><input type="checkbox" checked={latestOnly} onChange={e => setLatestOnly(e.target.checked)} /><span>Latest run of each flow</span></label>
            {hiddenRunCount > 0 && <label className="flow-toggle"><input type="checkbox" checked={showHiddenRuns} onChange={e => setShowHiddenRuns(e.target.checked)} /><span>Show hidden ({hiddenRunCount})</span></label>}
            {olderIds.length > 0 && <button className="btn btn-ghost btn-sm" title="Older runs are hidden from this list; reports and screenshots are kept"
              onClick={() => { if (window.confirm(`Hide ${olderIds.length} older run(s)? The latest run of each flow stays. Reports and screenshots are kept and can be shown again.`)) void hideRuns(olderIds, true) }}>
              <EyeOff size={13} /> Hide {olderIds.length} older run(s)</button>}
          </div>
          {listedRuns.length === 0 && <p className="muted">No runs match.</p>}
          {listedRuns.map(run => (
            <button key={run.run_id} className={cx('flow-run-item', activeRun?.run_id === run.run_id && 'active', run.hidden && 'is-hidden')} onClick={() => setActiveRun(run)}>
              <span className={cx('flow-run-dot', resultTone(run.result))} aria-hidden />
              <div><strong title={runTitle(run)}>{runTitle(run)}</strong>
                <small className="muted">{ago(run.finished_at)} · {run.environment}{run.hidden ? ' · hidden' : ''}</small></div>
              <span className={cx('badge', resultTone(run.result))}>{resultLabel(run.result)}</span>
            </button>
          ))}
        </div>
        <div>{activeRun ? <FlowReport report={activeRun} projectId={project.id} notify={notify}
          onRunAgain={planId => { const plan = plans.find(item => item.id === planId); if (plan) void runPlan(plan); else openPlan(planId) }}
          onOpenPlan={planId => { void loadAll(); openPlan(planId) }}
          onHide={(runId, hidden) => void hideRuns([runId], hidden)} />
          : <p className="muted">Pick a run.</p>}</div>
      </div>)}
  </div>
}
