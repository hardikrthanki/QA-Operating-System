import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Check, CheckCircle2, ListChecks, MousePointerClick, PenLine, Play, ShieldCheck, Square } from 'lucide-react'
import { request } from '../../lib/api'
import type { Environment, Project } from '../../lib/types'
import { cx } from '../../lib/ui'
import {
  STEP_SYNTAX, describeAction, insertIntoStep, showValue, valueName,
  type CalcRule, type FlowContext, type PlanDetail, type PlanSummary, type Recording, type RunReport,
} from './types'

type Stage = 1 | 2 | 3 | 4
type StartMode = 'describe' | 'case' | 'record'
const STAGES: Array<[Stage, string]> = [[1, 'Describe'], [2, 'Review steps'], [3, 'Verify outcomes'], [4, 'Safety & run']]
const JSON_HEADERS = { 'Content-Type': 'application/json' }

type CheckKind = 'screen' | 'hidden' | 'api' | 'change' | 'calc'
type CheckItem = { group: 'Screen' | 'Saved data' | 'Cross-module' | 'Calculation'; title: string; step: string; state: 'ready' | 'needs' ; note: string }

function defaultRecordName(): string {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `QA-TEST-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`
}

export function NewFlowWizard({
  project, envs, credentials, openPlanId, notify, onOpenSetup, onChanged, onRunFinished,
}: {
  project: Project
  envs: Environment[]
  credentials: string[]
  openPlanId: string | null
  notify: (text: string, kind?: 'success' | 'error') => void
  onOpenSetup: () => void
  onChanged: () => void
  onRunFinished: (report: RunReport) => void
}) {
  const [stage, setStage] = useState<Stage>(1)
  const [busy, setBusy] = useState(false)
  const [draftStartedAt, setDraftStartedAt] = useState<number | null>(null)
  const [clockNow, setClockNow] = useState(() => Date.now())
  const [draftError, setDraftError] = useState('')
  const [detail, setDetail] = useState<PlanDetail | null>(null)
  const [rules, setRules] = useState<CalcRule[]>([])

  const [envId, setEnvId] = useState(envs[0]?.id || '')
  const [loginRole, setLoginRole] = useState('')
  const [title, setTitle] = useState('')
  const [task, setTask] = useState('')
  const [outcome, setOutcome] = useState('')
  const [reviewUsability, setReviewUsability] = useState(true)
  const [startMode, setStartMode] = useState<StartMode>('describe')
  const [context, setContext] = useState<FlowContext | null>(null)
  const [caseQuery, setCaseQuery] = useState('')
  const [recording, setRecording] = useState<Recording | null>(null)
  const [recordWrites, setRecordWrites] = useState(false)

  const [editing, setEditing] = useState(false)
  const [textDraft, setTextDraft] = useState('')

  const [checkKind, setCheckKind] = useState<CheckKind>('screen')
  const [checkStep, setCheckStep] = useState(0)
  const [checkText, setCheckText] = useState('')
  const [apiPath, setApiPath] = useState('')
  const [apiField, setApiField] = useState('')
  const [apiOp, setApiOp] = useState('equals')
  const [apiValue, setApiValue] = useState('')
  const [beforeStep, setBeforeStep] = useState(0)
  const [changeBy, setChangeBy] = useState('')
  const [screenLabel, setScreenLabel] = useState('')
  const [ruleName, setRuleName] = useState('')
  const [newRule, setNewRule] = useState({ name: '', formula: '', source: '', tolerance: '0.01' })

  const [recordName, setRecordName] = useState(defaultRecordName)
  const [confirmWrites, setConfirmWrites] = useState(false)

  useEffect(() => { if (!envs.some(env => env.id === envId)) setEnvId(envs[0]?.id || '') }, [envs, envId])

  const loadDetail = useCallback(async (planId: string) => {
    const data = await request<PlanDetail>(`/projects/${project.id}/scenario-plans/${planId}`)
    setDetail(data)
    setTextDraft(data.text || '')
    setConfirmWrites(false)
    return data
  }, [project.id])

  const loadRules = useCallback(async () => {
    const profile = await request<{ rules: CalcRule[] }>(`/projects/${project.id}/test-profile`).catch(() => ({ rules: [] }))
    setRules(profile.rules || [])
  }, [project.id])

  useEffect(() => { void loadRules() }, [loadRules])

  useEffect(() => {
    request<FlowContext>(`/projects/${project.id}/scenario-plans/context`).then(setContext).catch(() => setContext(null))
  }, [project.id])

  useEffect(() => {
    if (!recording || recording.status !== 'recording') return
    const timer = window.setInterval(async () => {
      const state = await request<Recording>(`/projects/${project.id}/scenario-plans/record/${recording.id}`).catch(() => null)
      if (!state || state.status === 'recording') return
      setRecording(state)
      if (state.status === 'recorded' && state.plan_id) {
        await loadDetail(state.plan_id)
        onChanged()
        setStage(2)
        notify('Recording saved as a draft. Next, say what “done correctly” looks like.')
      } else notify(state.message || 'Nothing was recorded.', 'error')
    }, 1500)
    return () => window.clearInterval(timer)
  }, [recording, project.id, loadDetail, onChanged, notify])

  useEffect(() => {
    if (!openPlanId) return
    loadDetail(openPlanId).then(data => setStage(data.status === 'approved' ? 4 : 2)).catch(error => notify(error.message, 'error'))
  }, [openPlanId, loadDetail, notify])

  async function act<T>(work: () => Promise<T>, failure: string): Promise<T | undefined> {
    setBusy(true)
    try { return await work() } catch (error) {
      notify(error instanceof Error ? error.message : failure, 'error')
      return undefined
    } finally { setBusy(false) }
  }

  async function createDraft() {
    if (task.trim().length < 10) { notify('Describe the task in a sentence or two (at least 10 characters).', 'error'); return }
    setDraftError('')
    setDraftStartedAt(Date.now())
    setClockNow(Date.now())
    try {
      const created = await act(() => request<PlanSummary>(`/projects/${project.id}/scenario-plans/draft`, {
        method: 'POST', headers: JSON_HEADERS,
        body: JSON.stringify({ description: task.trim(), outcome: outcome.trim() || null, title: title.trim() || null, login_role: loginRole || null }),
      }), 'Could not create the draft')
      if (!created) { setDraftError('The draft was not created. The message above says why; you can change the task and try again.'); return }
      await opened(created)
    } finally { setDraftStartedAt(null) }
  }

  useEffect(() => {
    if (draftStartedAt === null) return
    const timer = window.setInterval(() => setClockNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [draftStartedAt])

  async function opened(created: PlanSummary) {
    await loadDetail(created.id)
    onChanged()
    setStage(2)
    notify(created.open_items.length ? `Draft ready. ${created.open_items.length} item(s) need your answer.` : 'Draft ready. Review the steps.')
  }

  async function fromTestCase(caseId: string) {
    const created = await act(() => request<PlanSummary>(`/projects/${project.id}/scenario-plans/from-test-case/${caseId}`, {
      method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ login_role: loginRole || null }),
    }), 'Could not create a flow from this test case')
    if (created) await opened(created)
  }

  async function startRecording() {
    if (!envId) { notify('Choose an allowlisted QA/UAT website first.', 'error'); return }
    const state = await act(() => request<Recording>(`/projects/${project.id}/scenario-plans/record`, {
      method: 'POST', headers: JSON_HEADERS,
      body: JSON.stringify({ environment_id: envId, login_role: loginRole || null, title: title.trim() || null, allow_test_writes: recordWrites }),
    }), 'Could not start recording')
    if (state) setRecording(state)
  }

  async function stopRecording() {
    const res = await request<{ stopping?: boolean }>(`/projects/${project.id}/scenario-plans/record/stop`, { method: 'POST' }).catch(() => null)
    if (!res?.stopping) { setRecording(null); notify('Recording stopped.'); return }
    notify('Finishing the recording…')
  }

  async function linkTestCase(caseId: string) {
    if (!detail) return
    const updated = await act(() => request<PlanSummary>(`/projects/${project.id}/scenario-plans/${detail.id}/link`, {
      method: 'PUT', headers: JSON_HEADERS, body: JSON.stringify({ test_case_id: caseId || null }),
    }), 'Could not link the test case')
    if (updated) { setDetail({ ...detail, test_case_id: updated.test_case_id }); onChanged() }
  }

  async function saveText(text: string, message = 'Steps updated.') {
    if (!detail) return false
    const updated = await act(() => request<PlanDetail>(`/projects/${project.id}/scenario-plans/${detail.id}/text`, {
      method: 'PUT', headers: JSON_HEADERS, body: JSON.stringify({ text }),
    }), 'Could not save the steps')
    if (!updated) return false
    setDetail(updated)
    setTextDraft(updated.text || '')
    setConfirmWrites(false)
    onChanged()
    notify(message)
    return true
  }

  async function duplicateAsDraft() {
    if (!detail?.text) return
    const created = await act(() => request<PlanSummary>(`/projects/${project.id}/scenario-plans/parse-text`, {
      method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ text: detail.text, title: `${detail.title} (edit)`.slice(0, 120) }),
    }), 'Could not copy the flow')
    if (!created) return
    await loadDetail(created.id)
    onChanged()
    setStage(2)
    setEditing(true)
  }

  const plan = detail?.plan
  const locked = detail?.status === 'approved'
  const valueNames = useMemo(() => {
    if (!plan) return [] as string[]
    const names = new Set(Object.keys(plan.inputs || {}))
    for (const step of plan.steps) for (const action of step.actions) {
      Object.keys(action.save || {}).forEach(name => names.add(name))
      if (action.save_as) names.add(action.save_as)
    }
    return [...names]
  }, [plan])

  const checks = useMemo<CheckItem[]>(() => {
    if (!plan) return []
    const items: CheckItem[] = []
    const ruleByName = new Map(rules.map(rule => [rule.name, rule]))
    for (const exp of plan.expectations) {
      items.push({ group: 'Screen', step: exp.step, state: 'ready', title: `${exp.kind === 'screen_text' ? 'Shows' : 'Does not show'} "${exp.text}"`, note: exp.source === 'agent_suggested' ? 'Suggested from your words' : 'You wrote this' })
    }
    for (const step of plan.steps) {
      for (const action of step.actions) {
        for (const check of action.checks || []) {
          const text = `${check.field} ${check.op.replace(/_/g, ' ')}${check.value !== undefined && check.value !== null ? ` ${showValue(check.value)}` : ''}${check.base ? ` from ${check.base}` : ''}`
          if (check.op === 'matches_rule') {
            const rule = ruleByName.get(String(check.value))
            items.push({
              group: 'Calculation', step: step.name, title: text,
              state: rule && rule.source ? 'ready' : 'needs',
              note: !rule ? `No rule named ${String(check.value)} yet — result will be Not verified` : rule.source ? `${rule.formula} (±${rule.tolerance}) — ${rule.source}` : 'Rule has no source — result will be Not verified',
            })
          } else if (check.base) {
            items.push({ group: 'Cross-module', step: step.name, title: text, state: 'ready', note: 'Before/after comparison' })
          } else {
            items.push({ group: 'Saved data', step: step.name, title: action.type === 'api_check' ? `${action.path}: ${text}` : text, state: 'ready', note: action.type === 'api_check' ? 'Read from the app API' : 'Saved value' })
          }
        }
      }
    }
    for (const item of detail?.open_items || []) {
      const match = /^Step '(.+)' has no expected result yet$/.exec(item)
      if (match) items.push({ group: 'Screen', step: match[1], state: 'needs', title: `No check for "${match[1]}"`, note: 'Needs expected value — add a check below' })
    }
    return items
  }, [plan, rules, detail?.open_items])

  async function addCheck() {
    if (!detail?.text || !plan) return
    const step = plan.steps[checkStep]
    if (!step) return
    let text = detail.text
    if (checkKind === 'screen' || checkKind === 'hidden') {
      if (!checkText.trim()) { notify('Type the text that should (or should not) show.', 'error'); return }
      text = insertIntoStep(text, checkStep, [`${checkKind === 'screen' ? 'Expect' : 'Forbid'} ${checkText.trim()}`])
    } else if (checkKind === 'api') {
      if (!apiPath.startsWith('/') || !apiField.trim()) { notify('Give the API path (starting with /) and the field to check.', 'error'); return }
      const needsValue = apiOp !== 'not_empty'
      if (needsValue && !apiValue.trim()) { notify('Give the expected value. PIOS does not guess it.', 'error'); return }
      text = insertIntoStep(text, checkStep, [`API ${apiPath.trim()} check ${apiField.trim()} ${apiOp}${needsValue ? ` ${apiValue.trim()}` : ''}`])
    } else if (checkKind === 'change') {
      if (!apiPath.startsWith('/') || !apiField.trim() || !/^-?\d+(\.\d+)?$/.test(changeBy.trim())) { notify('Give the API path, the field, and the expected change as a number.', 'error'); return }
      if (beforeStep >= checkStep) { notify('The "before" step must come earlier than the step being checked.', 'error'); return }
      const name = valueName(apiField.split('.').pop() || apiField)
      text = insertIntoStep(text, checkStep, [`API ${apiPath.trim()} save ${name}_after = ${apiField.trim()}`, `Compare ${name}_after increased_by ${changeBy.trim()} from ${name}_before`])
      text = insertIntoStep(text, beforeStep, [`API ${apiPath.trim()} save ${name}_before = ${apiField.trim()}`])
    } else {
      if (!screenLabel.trim()) { notify('Give the label shown next to the number on screen (for example "Net P&L:").', 'error'); return }
      let name = ruleName
      if (!name) {
        if (!newRule.name.trim() || !newRule.formula.trim()) { notify('Pick a rule, or give the new rule a name and formula.', 'error'); return }
        const saved = await act(async () => {
          const profile = await request<Record<string, unknown> & { rules: CalcRule[] }>(`/projects/${project.id}/test-profile`)
          const rule = { name: valueName(newRule.name), formula: newRule.formula.trim(), source: newRule.source.trim(), tolerance: Number(newRule.tolerance) || 0 }
          await request(`/projects/${project.id}/test-profile`, {
            method: 'PUT', headers: JSON_HEADERS,
            body: JSON.stringify({ ...profile, rules: [...(profile.rules || []).filter(r => r.name !== rule.name), rule] }),
          })
          return rule.name
        }, 'Could not save the rule')
        if (!saved) return
        name = saved
        await loadRules()
      }
      const captured = valueName(screenLabel)
      text = insertIntoStep(text, checkStep, [`Capture ${captured} after ${screenLabel.trim()}`, `Compare ${captured} matches_rule ${name}`])
    }
    if (await saveText(text, 'Check added.')) {
      setCheckText(''); setApiValue(''); setChangeBy(''); setScreenLabel('')
    }
  }

  async function approveAndRun(runAfter: boolean) {
    if (!detail) return
    const env = envs.find(e => e.id === envId)
    if (runAfter && !env) { notify('Choose an allowlisted QA/UAT website first.', 'error'); return }
    const result = await act(async () => {
      if (detail.status !== 'approved') {
        await request(`/projects/${project.id}/scenario-plans/${detail.id}/approve`, {
          method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ fingerprint: detail.fingerprint, confirm_data_changes: confirmWrites }),
        })
      }
      if (!runAfter) return null
      return request<RunReport>(`/projects/${project.id}/scenario-plans/${detail.id}/run`, {
        method: 'POST', headers: JSON_HEADERS,
        body: JSON.stringify({ environment_id: envId, shared_record_name: recordName.trim() || null, review_usability: reviewUsability }),
      })
    }, runAfter ? 'Run failed' : 'Approval failed')
    onChanged()
    if (result === undefined) { await loadDetail(detail.id).catch(() => {}); return }
    if (result) onRunFinished(result)
    else { await loadDetail(detail.id); notify('Approved. You can run it any time.') }
  }

  async function stopRun() {
    await request(`/projects/${project.id}/live-run/stop`, { method: 'POST' }).catch(() => {})
    notify('Stop requested. The current step finishes or is stopped safely; later steps do not run.')
  }

  const env = envs.find(e => e.id === envId)
  const writes = Boolean(detail?.writes_data)
  const sandboxOk = !writes || Boolean(env?.allows_test_writes)
  const blockers = [
    ...(detail?.status === 'approved' ? [] : detail?.open_items || []),
    ...(!env ? ['Choose an allowlisted QA/UAT website.'] : []),
    ...(!sandboxOk ? [`${env?.name} is not marked "May create QA-TEST records" in Settings.`] : []),
    ...(writes && detail?.status !== 'approved' && !confirmWrites ? ['Confirm the data changes below.'] : []),
  ]
  const modules = plan ? [...new Set(plan.steps.flatMap(step => step.modules))] : []
  const signIn = plan?.login_role ? `Saved login: ${plan.login_role}` : plan?.demo_account ? `Demo account: ${plan.demo_account}` : 'No sign-in'

  const sidePanel = plan && <aside className="flow-side">
    <h3>Flow</h3>
    <p className="flow-side-title">{detail?.title}</p>
    <dl>
      <dt>Sign in</dt><dd>{signIn}</dd>
      <dt>Modules affected</dt><dd>{modules.length ? modules.join(' → ') : 'Not stated (add "Module:" lines)'}</dd>
      <dt>Data</dt><dd>{writes ? 'Saves QA-TEST data in marked steps' : 'Read-only: every save is blocked'}</dd>
      <dt>Status</dt><dd>{locked ? 'Approved — locked' : 'Draft'}</dd>
    </dl>
    <h3>Test data</h3>
    <p className="muted">Use a dedicated QA login and QA-TEST records. Don't enter real customer, brokerage or payment data.</p>
  </aside>

  return <div className="flow-wizard">
    <ol className="flow-stepper">
      {STAGES.map(([id, label]) => (
        <li key={id}>
          <button className={cx('flow-stage', stage === id && 'active', stage > id && 'done')} disabled={id > 1 && !detail}
            onClick={() => setStage(id)}>
            <span className="flow-stage-num">{stage > id ? <Check size={13} /> : id}</span>{label}
          </button>
        </li>
      ))}
    </ol>

    {stage === 1 && <section className="card e2e-card">
      <div className="flow-card-head">
        <div>
          <h2>New flow</h2>
          <p className="muted">
            {context?.screens.length
              ? `PIOS knows ${context.screens.length} screens of this app.`
              : 'Tip: run Explore first so PIOS knows your app’s screens and buttons.'}
          </p>
        </div>
        <div className="flow-chips" role="tablist" aria-label="How to start">
          <button role="tab" className={cx('flow-chip', startMode === 'describe' && 'active')} onClick={() => setStartMode('describe')}><PenLine size={13} /> Describe</button>
          <button role="tab" className={cx('flow-chip', startMode === 'record' && 'active')} onClick={() => setStartMode('record')}><MousePointerClick size={13} /> Record</button>
          <button role="tab" className={cx('flow-chip', startMode === 'case' && 'active')} onClick={() => setStartMode('case')}><ListChecks size={13} /> From test case ({context?.test_cases.length ?? 0})</button>
        </div>
      </div>

      <div className="flow-site-line">
        {!envs.length ? <><span>No test website yet.</span><button className="btn btn-ghost btn-sm" onClick={onOpenSetup}>Add your website in Settings</button></>
          : envs.length === 1 ? <><span>Website: <strong>{envs[0].name}</strong> <span className="muted">{envs[0].base_url}</span></span>
            <button className="link-btn" onClick={onOpenSetup}>Settings</button></>
          : <label className="field"><span>Website</span>
            <select value={envId} onChange={e => setEnvId(e.target.value)}>
              {envs.map(e => <option key={e.id} value={e.id}>{e.name} — {e.base_url}</option>)}
            </select></label>}
      </div>

      {startMode === 'describe' && <>
        <label className="field">
          <span>What should PIOS do?</span>
          <textarea rows={4} value={task} onChange={e => setTask(e.target.value)}
            placeholder={'Example: Open Installations, filter Zone by West, check the table shows West, then click Reset.'} />
        </label>
        <label className="field">
          <span>Expected result <em className="muted">(optional — put exact text in "quotes")</em></span>
          <input value={outcome} onChange={e => setOutcome(e.target.value)} placeholder={'The screen shows "Order placed"'} />
        </label>
        <details className="flow-syntax">
          <summary>Write exact step lines instead</summary>
          <div className="e2e-help">{STEP_SYNTAX.map(([example, meaning]) => <Fragment key={example}><code>{example}</code><span className="muted">{meaning}</span></Fragment>)}</div>
        </details>
      </>}

      {startMode === 'case' && <div className="flow-case-pick">
        {!context?.test_cases.length ? <p className="muted">No approved test cases yet. Approve test cases on the Requirements or Run Tests screens, then they appear here.</p> : <>
          <input value={caseQuery} onChange={e => setCaseQuery(e.target.value)} placeholder="Search approved test cases" />
          <ul className="flow-case-list">
            {context.test_cases.filter(item => item.title.toLowerCase().includes(caseQuery.toLowerCase())).slice(0, 30).map(item => (
              <li key={item.id}>
                <div>
                  <strong>{item.title}</strong>
                  <small className="muted">{item.steps.length} step{item.steps.length === 1 ? '' : 's'}{item.has_live_plan ? ' · has a Live QA plan' : ''} · expected: {item.expected_result || 'not stated'}</small>
                </div>
                <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => void fromTestCase(item.id)}>Use this</button>
              </li>
            ))}
          </ul>
          <small className="muted">The flow stays linked to the test case, so each run is recorded in its execution history and counts on the Dashboard and Release.</small>
        </>}
      </div>}

      {startMode === 'record' && <div className="flow-record">
        {recording?.status === 'recording' ? <div className="flow-recording-live">
          <span className="flow-rec-dot" />
          <div><strong>Recording…</strong><small className="muted">A browser window opened on {envs.find(e => e.id === envId)?.name}. Do the task there, then close that window or click Stop.</small></div>
          <button className="btn btn-danger btn-sm" onClick={() => void stopRecording()}><Square size={13} /> Stop recording</button>
        </div> : <>
          <ul className="flow-guarantees">
            <li>PIOS records screens, button names, field names, typed values and choices — never passwords, PINs or anything on the sign-in screen.</li>
            <li>Other sites are blocked. Typed values containing QA-TEST become the run's record name.</li>
            <li>You still add what “done correctly” looks like before approval.</li>
          </ul>
          <label className="flow-toggle">
            <input type="checkbox" checked={recordWrites} disabled={!envs.find(e => e.id === envId)?.allows_test_writes}
              onChange={e => setRecordWrites(e.target.checked)} />
            <span><strong>Let the app save QA-TEST records while I record</strong>
              <small className="muted">{envs.find(e => e.id === envId)?.allows_test_writes ? 'Only saves that carry QA-TEST go through; everything else is blocked.' : 'Only on environments marked “May create QA-TEST records”. Without it every save is blocked while recording.'}</small></span>
          </label>
          {recording && recording.status !== 'recorded' && <p className="flow-warn-text">{recording.message}</p>}
        </>}
      </div>}

      <details className="flow-options">
        <summary>Options <span className="muted">name, sign-in, usability review</span></summary>
        <div className="form-grid">
          <label className="field"><span>Flow name <em className="muted">(optional)</em></span>
            <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Trader places a call order" /></label>
          <label className="field">
            <span>Sign in with a saved login</span>
            <select value={loginRole} onChange={e => setLoginRole(e.target.value)}>
              <option value="">{credentials.length ? 'No — use the website’s saved sign-in, or none' : 'No saved logins'}</option>
              {credentials.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
            <small className="muted">Not needed when you signed in once in Settings (OTP / SSO).</small>
          </label>
          <label className="flow-toggle">
            <input type="checkbox" checked={reviewUsability} onChange={e => setReviewUsability(e.target.checked)} />
            <span><strong>Also review usability</strong><small className="muted">Report extra effort the run shows (repeated entry, going back, slow screens) with evidence.</small></span>
          </label>
        </div>
      </details>
      <div className="flow-actions">
        <span className="muted">Before execution you review the steps and checks. A run that changes data needs your explicit confirmation.</span>
        {startMode === 'describe' && draftStartedAt !== null && <span className="muted flow-draft-wait">
          PIOS is writing the steps with the local model. On this computer that often takes 1–3 minutes. Exploring the app first lets PIOS match your words instantly, without the model.</span>}
        {startMode === 'describe' && draftError && <span className="flow-warn-text">{draftError}</span>}
        {startMode === 'describe' && <button className="btn btn-primary" onClick={() => void createDraft()} disabled={busy}>{busy ? `Drafting… ${Math.floor((clockNow - (draftStartedAt ?? clockNow)) / 1000)} s` : 'Create test draft'}</button>}
        {startMode === 'record' && recording?.status !== 'recording' && <button className="btn btn-primary" onClick={() => void startRecording()} disabled={busy || !envId}>
          <MousePointerClick size={15} /> Start recording</button>}
      </div>
    </section>}

    {stage === 2 && plan && <div className="flow-grid">
      <section className="card e2e-card">
        <div className="flow-card-head">
          <div><h2>Review the steps</h2><p className="muted">This is exactly what PIOS will do. Edit anything that is not right.</p></div>
          {!locked && detail?.text && !editing && <button className="btn btn-ghost btn-sm" onClick={() => setEditing(true)}>Edit steps</button>}
          {locked && detail?.text && <button className="btn btn-ghost btn-sm" onClick={() => void duplicateAsDraft()} disabled={busy}>Copy as new draft to edit</button>}
        </div>
        {plan.clarifications.length > 0 && <div className="flow-attention">
          <AlertTriangle size={16} />
          <div><strong>PIOS needs your answer</strong>
            <ul>{plan.clarifications.map((q, i) => <li key={i}>{q}</li>)}</ul>
            <small className="muted">Edit the steps: add what is asked, then delete its “Question:” line.</small>
          </div>
        </div>}
        {detail?.grounding && detail.grounding.notes.length > 0 && <div className="flow-note">
          <strong>Check these</strong>
          <ul>{detail.grounding.notes.map((note, i) => <li key={i}>{note}</li>)}</ul>
        </div>}
        {detail?.grounding && detail.grounding.matched.length > 0 && <details className="flow-matched">
          <summary><CheckCircle2 size={14} /> Matched {detail.grounding.matched.length} name{detail.grounding.matched.length === 1 ? '' : 's'} to what PIOS saw in the app</summary>
          <ul>{detail.grounding.matched.map((item, i) => <li key={i}>{item}</li>)}</ul>
        </details>}
        {detail?.repaired_from && <p className="muted">This draft fixes a control name in an approved flow. Approve it to use the fix; the original stays unchanged.</p>}
        {editing ? <div>
          <textarea className="flow-text" rows={Math.min(30, Math.max(10, textDraft.split('\n').length + 2))} value={textDraft} onChange={e => setTextDraft(e.target.value)} />
          <details className="flow-syntax"><summary>Line syntax</summary>
            <div className="e2e-help">{STEP_SYNTAX.map(([example, meaning]) => <Fragment key={example}><code>{example}</code><span className="muted">{meaning}</span></Fragment>)}</div>
          </details>
          <div className="flow-actions">
            <button className="btn btn-ghost" onClick={() => { setEditing(false); setTextDraft(detail?.text || '') }}>Cancel</button>
            <button className="btn btn-primary" disabled={busy} onClick={async () => { if (await saveText(textDraft)) setEditing(false) }}>Save steps</button>
          </div>
        </div> : <ol className="flow-steps">
          {plan.steps.map((step, i) => (
            <li key={step.name}>
              <div className="flow-step-head">
                <span className="flow-step-num">{i + 1}</span>
                <strong>{step.name}</strong><code>{step.path}</code>
                {step.modules.map(m => <span key={m} className="badge muted">{m}</span>)}
                {step.writes_data && <span className="badge warning">Saves data</span>}
              </div>
              {step.actions.length > 0 ? <ul>{step.actions.map((a, j) => <li key={j}>{describeAction(a)}</li>)}</ul>
                : <p className="muted">Open the screen only.</p>}
            </li>
          ))}
        </ol>}
        {!detail?.text && detail?.text_note && <p className="muted">{detail.text_note}</p>}
        <div className="flow-actions">
          <button className="btn btn-ghost" onClick={() => { setDetail(null); setEditing(false); setStage(1) }}>Start a different flow</button>
          <button className="btn btn-primary" onClick={() => setStage(3)} disabled={editing}>Continue: Verify outcomes</button>
        </div>
      </section>
      {sidePanel}
    </div>}

    {stage === 3 && plan && <div className="flow-grid">
      <section className="card e2e-card">
        <h2>What should PIOS verify?</h2>
        <p className="muted">Checks that prove the workflow worked — not only that a page appeared.</p>
        {(['Screen', 'Saved data', 'Cross-module', 'Calculation'] as const).filter(group => checks.some(item => item.group === group)).map(group => {
          const items = checks.filter(item => item.group === group)
          return <div key={group} className="flow-check-group">
            <h3>{group === 'Cross-module' ? 'Cross-module impact' : group}</h3>
            {items.map((item, i) => (
              <div key={i} className={cx('flow-check', item.state === 'needs' && 'needs')}>
                <span className="flow-check-icon">{item.state === 'ready' ? <Check size={14} /> : '!'}</span>
                <div><strong>{item.title}</strong><small className="muted">{item.step} · {item.note}</small></div>
                <span className={cx('badge', item.state === 'ready' ? 'muted' : 'warning')}>{item.state === 'ready' ? 'Ready' : 'Needs expected value'}</span>
              </div>
            ))}
          </div>
        })}
        {(() => {
          const missing = (['Saved data', 'Cross-module', 'Calculation'] as const).filter(group => !checks.some(item => item.group === group))
          return missing.length > 0 && <p className="muted">No {missing.map(g => g === 'Cross-module' ? 'before/after' : g.toLowerCase()).join(', ')} checks yet. {writes ? 'This flow saves data — consider checking the saved record and its effect on other modules.' : 'Add them if the task should change or calculate something.'}</p>
        })()}

        {!locked && detail?.text && <div className="flow-add-check">
          <h3>Add a check</h3>
          <div className="form-grid">
            <label className="field"><span>Type</span>
              <select value={checkKind} onChange={e => setCheckKind(e.target.value as CheckKind)}>
                <option value="screen">Screen shows text</option>
                <option value="hidden">Screen must not show text</option>
                <option value="api">Saved data (API value)</option>
                <option value="change">Before / after change</option>
                <option value="calc">Calculation rule</option>
              </select>
            </label>
            <label className="field"><span>{checkKind === 'change' ? 'Check “after” in step' : 'In step'}</span>
              <select value={checkStep} onChange={e => setCheckStep(Number(e.target.value))}>
                {plan.steps.map((s, i) => <option key={s.name} value={i}>{i + 1}. {s.name}</option>)}
              </select>
            </label>
          </div>
          {(checkKind === 'screen' || checkKind === 'hidden') && <label className="field"><span>Text</span>
            <input value={checkText} onChange={e => setCheckText(e.target.value)} placeholder={checkKind === 'screen' ? 'Order placed' : 'Something went wrong'} /></label>}
          {(checkKind === 'api' || checkKind === 'change') && <div className="form-grid">
            <label className="field"><span>API path (same site)</span><input value={apiPath} onChange={e => setApiPath(e.target.value)} placeholder="/api/orders?reference={{record_name}}" /></label>
            <label className="field"><span>Field</span><input value={apiField} onChange={e => setApiField(e.target.value)} placeholder="items.0.quantity" /></label>
            {checkKind === 'api' ? <>
              <label className="field"><span>Check</span>
                <select value={apiOp} onChange={e => setApiOp(e.target.value)}>
                  <option value="equals">equals</option><option value="contains">contains</option><option value="not_equals">is not</option><option value="not_empty">is filled in</option>
                </select></label>
              {apiOp !== 'not_empty' && <label className="field"><span>Expected value</span><input value={apiValue} onChange={e => setApiValue(e.target.value)} placeholder="50" /></label>}
            </> : <>
              <label className="field"><span>“Before” value read in step</span>
                <select value={beforeStep} onChange={e => setBeforeStep(Number(e.target.value))}>
                  {plan.steps.map((s, i) => <option key={s.name} value={i}>{i + 1}. {s.name}</option>)}
                </select></label>
              <label className="field"><span>Expected change</span><input value={changeBy} onChange={e => setChangeBy(e.target.value)} placeholder="50" /></label>
            </>}
          </div>}
          {checkKind === 'calc' && <>
            <div className="form-grid">
              <label className="field"><span>Number on screen, after the label</span><input value={screenLabel} onChange={e => setScreenLabel(e.target.value)} placeholder="Net P&L:" /></label>
              <label className="field"><span>Rule</span>
                <select value={ruleName} onChange={e => setRuleName(e.target.value)}>
                  <option value="">New rule…</option>
                  {rules.map(rule => <option key={rule.name} value={rule.name}>{rule.name} = {rule.formula}</option>)}
                </select></label>
            </div>
            {!ruleName && <div className="form-grid">
              <label className="field"><span>Rule name</span><input value={newRule.name} onChange={e => setNewRule({ ...newRule, name: e.target.value })} placeholder="net_pnl" /></label>
              <label className="field"><span>Formula</span><input value={newRule.formula} onChange={e => setNewRule({ ...newRule, formula: e.target.value })} placeholder="(ltp - avg_price) * qty" /></label>
              <label className="field"><span>Source (requirement or spec)</span><input value={newRule.source} onChange={e => setNewRule({ ...newRule, source: e.target.value })} placeholder="Trading spec 4.2" /></label>
              <label className="field"><span>Tolerance (±)</span><input value={newRule.tolerance} onChange={e => setNewRule({ ...newRule, tolerance: e.target.value })} /></label>
            </div>}
            <small className="muted">The formula may use {valueNames.length ? valueNames.join(', ') : 'Input values and values remembered earlier'}. PIOS computes the expected number itself; a rule without a source is reported as Not verified.</small>
          </>}
          <div className="flow-actions"><span /><button className="btn btn-ghost" onClick={() => void addCheck()} disabled={busy}>Add check</button></div>
        </div>}
        <div className="flow-actions">
          <button className="btn btn-ghost" onClick={() => setStage(2)}>Back: Review steps</button>
          <button className="btn btn-primary" onClick={() => setStage(4)}>Continue: Safety & run</button>
        </div>
      </section>
      <aside className="flow-side">
        <h3>Calculation rules</h3>
        {rules.length === 0 ? <p className="muted">None yet. Add one with “Calculation rule”.</p> : <ul className="flow-rules">
          {rules.map(rule => <li key={rule.name}><code>{rule.name} = {rule.formula}</code>
            <small className={rule.source ? 'muted' : 'flow-warn-text'}>{rule.source || 'No source — results will be Not verified'}{rule.tolerance ? ` · ±${rule.tolerance}` : ''}</small></li>)}
        </ul>}
        <h3>How results are judged</h3>
        <p className="muted">Pass and Fail need a known expected result. Missing values, rules without a source, or checks that could not run are <strong>Not verified</strong> — never Pass.</p>
      </aside>
    </div>}

    {stage === 4 && plan && <div className="flow-grid">
      <section className="card e2e-card">
        <h2>Safety & run</h2>
        <p className="muted">Check where this runs and what it may change.</p>
        <div className="form-grid">
          <label className="field"><span>Test website</span>
            <select value={envId} onChange={e => setEnvId(e.target.value)}>
              {envs.map(e => <option key={e.id} value={e.id}>{e.name} — {e.base_url}</option>)}
            </select>
            <small className="muted">Production and read-only environments are never used.</small>
          </label>
          <div className="field"><span>Sign in</span><div className="flow-static">{signIn}</div></div>
          <label className="field"><span>Record each run as an execution of</span>
            <select value={detail?.test_case_id || ''} disabled={busy} onChange={e => void linkTestCase(e.target.value)}>
              <option value="">No test case — runs appear under Results only</option>
              {(context?.test_cases || []).map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
            <small className="muted">Linked runs count in Run Tests history, the Dashboard and Release.</small>
          </label>
        </div>
        {writes ? <div className="flow-safety">
          <h3>This flow saves data</h3>
          <ul>{plan.data_changes.map((item, i) => <li key={i}>{item}</li>)}</ul>
          <p className={sandboxOk ? 'flow-ok-text' : 'flow-warn-text'}>
            {sandboxOk ? <><ShieldCheck size={14} /> {env?.name} is marked as a QA-TEST sandbox.</>
              : <><AlertTriangle size={14} /> {env?.name || 'This website'} is not marked “May create QA-TEST records”. <button className="btn btn-ghost btn-sm" onClick={onOpenSetup}>Open Settings</button></>}
          </p>
          <label className="field"><span>Test record name (used for {'{{record_name}}'}; must start with QA-TEST)</span>
            <input value={recordName} onChange={e => setRecordName(e.target.value)} /></label>
          {!locked && <label className="flow-toggle">
            <input type="checkbox" checked={confirmWrites} onChange={e => setConfirmWrites(e.target.checked)} />
            <span>I confirm these QA-TEST changes may be made on {env?.name || 'the test website'}.</span>
          </label>}
        </div> : <p className="flow-ok-text"><ShieldCheck size={14} /> Read-only: every save request is blocked during this run.</p>}
        <label className="flow-toggle">
          <input type="checkbox" checked={reviewUsability} onChange={e => setReviewUsability(e.target.checked)} />
          <span><strong>Also review usability</strong><small className="muted">Observed friction and labelled suggestions, alongside the business result.</small></span>
        </label>
        {blockers.length > 0 && <div className="flow-attention">
          <AlertTriangle size={16} />
          <div><strong>Before it can run</strong><ul>{blockers.map((b, i) => <li key={i}>{b}</li>)}</ul></div>
        </div>}
        <div className="flow-actions">
          <button className="btn btn-ghost" onClick={() => setStage(3)}>Back</button>
          <div className="head-actions">
            {busy && <button className="btn btn-danger btn-sm" onClick={() => void stopRun()}><Square size={13} /> Stop</button>}
            {!locked && <button className="btn btn-ghost" disabled={busy || (detail?.open_items.length ?? 0) > 0 || (writes && !confirmWrites)} onClick={() => void approveAndRun(false)}>
              <CheckCircle2 size={15} /> Approve only</button>}
            <button className="btn btn-primary" disabled={busy || blockers.length > 0} onClick={() => void approveAndRun(true)}>
              <Play size={15} /> {busy ? 'Running…' : locked ? 'Run flow' : 'Approve and run'}</button>
          </div>
        </div>
      </section>
      <aside className="flow-side">
        <h3>What PIOS guarantees</h3>
        <ul className="flow-guarantees">
          <li>Only the chosen test website (and its API) is contacted; other sites are blocked.</li>
          <li>Saves happen only in steps marked “Saves data”, and each must carry the QA-TEST marker or target a record made in this run.</li>
          <li>Approval covers this exact version; any edit needs a new approval.</li>
          <li>You can stop at any time; steps after the stop do not run.</li>
          <li>Missing expectations give Not verified, never Pass.</li>
        </ul>
      </aside>
    </div>}
  </div>
}
