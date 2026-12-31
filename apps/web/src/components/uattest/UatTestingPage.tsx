import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Check as CheckIcon, Plus, Settings2 } from 'lucide-react'
import { downloadFile, request } from '../../lib/api'
import type { Project } from '../../lib/types'
import { cx } from '../../lib/ui'
import type { Screen } from '../Shell'
import { COVERAGE_LABELS, COVERAGE_TONES, openUatWith, RESULT_LABELS, RESULT_TONES } from '../uat/types'
import type { UatResult, UatRound } from '../uat/types'
import { AccessPanel } from './AccessPanel'
import { BuildPanel } from './BuildPanel'
import type { BuildKind } from './BuildPanel'
import { CheckEditor } from './CheckEditor'
import { ChecksPanel, NO_FILTER, RESULTS, ResultBadge } from './ChecksPanel'
import type { Filter } from './ChecksPanel'
import { CoveragePanel } from './CoveragePanel'
import { PlanPanel } from './PlanPanel'
import { ReviewPanel } from './ReviewPanel'
import { SiteMapPanel } from './SiteMapPanel'
import { RolesPanel, SettingsPanel } from './SetupPanels'
import { Menu, nextStep, STEP_TABS, StepBar, stepOf, tabDone } from './steps'
import type { Prepared, Step, Tab } from './steps'
import { blankCheck, message, send, STATUS_LABELS, toInput, upload } from './types'
import type { Check, CheckInput, RoundDetail, Setup, Severity, TestRound } from './types'

/** The Checks step shows either the list or one of these forms, never both. */
type Form = { kind: 'build'; kinds?: BuildKind[] } | { kind: 'edit'; initial: CheckInput; current?: Check } | { kind: 'source' } | { kind: 'approve'; list: Check[] } | { kind: 'copy'; check: Check }

export function UatTestingPage({ active, notify, onNavigate }: {
  active: Project | null; notify: (text: string, kind?: 'success' | 'error') => void; onNavigate: (screen: Screen) => void
}) {
  const projectId = active?.id || ''
  const root = `/projects/${projectId}/uat-testing`
  const envs = useMemo(() => (active?.environments || []).filter(e => e.is_allowlisted && !e.is_read_only && e.base_url), [active])
  const [setup, setSetup] = useState<Setup | null>(null)
  const [rounds, setRounds] = useState<TestRound[] | null>(null)
  const [roundId, setRoundId] = useState('')
  const [round, setRound] = useState<RoundDetail | null>(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<Tab>('checks')
  const [busy, setBusy] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState<Form | null>(null)
  const [prepared, setPrepared] = useState<Prepared | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [confirmWrites, setConfirmWrites] = useState(false)
  const [open, setOpen] = useState('')
  const [filter, setFilter] = useState<Filter>(NO_FILTER)
  const [reviewId, setReviewId] = useState('')
  const [reviewAll, setReviewAll] = useState(false)
  const importPicker = useRef<HTMLInputElement>(null)
  const flowPicker = useRef<HTMLInputElement>(null)

  const loadSetup = useCallback(async () => { if (projectId) setSetup(await request<Setup>(`${root}/setup`)) }, [projectId, root])
  const loadRounds = useCallback(async () => {
    if (!projectId) return
    const rows = await request<TestRound[]>(`${root}/rounds`)
    setRounds(rows)
    setRoundId(id => rows.some(r => r.id === id) ? id : rows[0]?.id || '')
  }, [projectId, root])
  const base = `${root}/rounds/${roundId}`
  const currentId = useRef(roundId)
  currentId.current = roundId
  const loadPrepared = useCallback(async () => {
    if (!roundId) return
    const row = await request<Prepared>(`${root}/rounds/${roundId}/prepared`)
    if (currentId.current === roundId) setPrepared(row)
  }, [root, roundId])
  const loadRound = useCallback(async () => {
    if (!roundId) { setRound(null); return }
    const row = await request<RoundDetail>(`${root}/rounds/${roundId}`)
    if (currentId.current === roundId) setRound(row)
  }, [root, roundId])

  useEffect(() => { Promise.all([loadSetup(), loadRounds()]).catch(err => setError(message(err, 'Could not load UAT Testing'))) }, [loadSetup, loadRounds])
  useEffect(() => {
    setRound(null); setPrepared(null); setPicked(new Set()); setForm(null); setOpen(''); setReviewId(''); setFilter(NO_FILTER)
    loadPrepared().catch(() => undefined)
    loadRound().catch(err => setError(message(err, 'Could not load this round')))
  }, [loadRound, loadPrepared])
  // A round opens on the step that needs attention, unless a person already chose one.
  const placed = useRef('')
  useEffect(() => {
    if (!round || placed.current === round.id) return
    placed.current = round.id
    setTab(round.counts.needs_review ? 'review' : round.counts.total ? 'checks' : 'plan')
  }, [round])
  // Brings the form into view when it opens, and the check back into view when it closes.
  const formBox = useRef<HTMLDivElement>(null)
  const hadForm = useRef(false)
  useEffect(() => {
    if (form) formBox.current?.scrollIntoView({ block: 'start' })
    else if (hadForm.current && open) document.getElementById(`check-${open}`)?.scrollIntoView({ block: 'center' })
    hadForm.current = Boolean(form)
  }, [form])
  const running = round?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => { loadRound().catch(() => undefined) }, 2500)
    return () => window.clearInterval(timer)
  }, [running, loadRound])

  const refresh = useCallback(async () => { await Promise.all([loadRound(), loadRounds(), loadPrepared().catch(() => undefined)]) }, [loadRound, loadRounds, loadPrepared])
  async function act(work: () => Promise<unknown>, done?: string) {
    setBusy(true)
    try { await work(); if (done) notify(done); await refresh(); return true }
    catch (err) { notify(message(err, 'That did not work'), 'error'); return false }
    finally { setBusy(false) }
  }

  const checks = round?.checks || []
  if (!active) return <div className="empty-state panel"><h3>Choose a project first</h3><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>

  const reviewQueue = checks.filter(c => c.run_status === 'done' && (reviewAll || !c.review.result))
  const reviewing = reviewQueue.find(c => c.id === reviewId) || reviewQueue[0]
  const counts = round?.counts
  const waiting = checks.filter(c => c.approval_status === 'approved' && c.run_status !== 'done').length

  async function createRound() {
    setBusy(true)
    try {
      const row = await send<TestRound>(`${root}/rounds`, 'POST', { title: newTitle, environment_id: envs[0]?.id || null })
      setNewTitle(''); setCreating(false); placed.current = row.id; setTab(setup?.roles.length ? 'plan' : 'roles'); setRoundId(row.id); await loadRounds()
    } catch (err) { notify(message(err, 'Could not create the round'), 'error') } finally { setBusy(false) }
  }
  async function saveCheck(value: CheckInput) {
    const current = form?.kind === 'edit' ? form.current : undefined
    const ok = await act(() => current ? send(`${base}/checks/${current.id}`, 'PUT', value) : send(`${base}/checks`, 'POST', { checks: [value] }), 'Check saved.')
    if (ok) setForm(null)
  }
  function startApprove(list: Check[]) { setConfirmWrites(false); setForm({ kind: 'approve', list }) }
  async function approve(list: Check[]) {
    const ready = list.filter(c => !c.approval_problem)
    const ok = await act(() => send(`${base}/checks/approve`, 'POST', { checks: ready.map(c => ({ id: c.id, fingerprint: c.fingerprint })), confirm_data_changes: confirmWrites }),
      `Approved ${ready.length} checks.`)
    if (ok) { setForm(null); setPicked(new Set()) }
  }
  const run = (scope: string, ids: string[] = []) => act(() => send(`${base}/run`, 'POST', { scope, ids }), 'The round is running in the background.')
  const copyRound = () => act(async () => { const r = await send<TestRound>(`${base}/copy`, 'POST'); setRoundId(r.id) }, 'Created a retest round.')
  function showChecks(next: Partial<Filter>, openId = '') { setForm(null); setFilter({ ...NO_FILTER, ...next }); setOpen(openId); setTab('checks') }
  function showResult(id: string) { setReviewAll(true); setReviewId(id); setTab('review') }
  function goStep(step: Step) { if (stepOf(tab) !== step) setTab((STEP_TABS[step].find(([id]) => step === 'prepare' && !tabDone(id, prepared)) || STEP_TABS[step][0])[0]) }
  const step = stepOf(tab)
  const next = round && setup ? nextStep(round, setup, prepared) : null
  function doNext() {
    if (!next) return
    if (next.work === 'run') void run('pending')
    else if (next.work === 'copy') void copyRound()
    else if (next.work === 'build') { setForm({ kind: 'build' }); setTab('checks') }
    else if (next.tab === 'checks') showChecks({ state: next.state || '' })
    else if (next.tab) { if (next.tab === 'review') setReviewAll(false); setTab(next.tab) }
  }

  return <div className="page-stack uat-page ut-page">
    <div className="page-heading">
      <div>
        <h2>UAT Testing</h2>
        <p>Run a full acceptance round on your test website, one step at a time.</p>
      </div>
      <button className="primary-btn" onClick={() => setCreating(true)}><Plus size={15} />New round</button>
    </div>
    {error && <div className="warn-box" role="alert">{error}</div>}
    {!rounds && !error && <p className="muted">Loading UAT Testing…</p>}
    {envs.length === 0 && <div className="empty-box"><div><strong>No test website yet.</strong> Add your QA or UAT address in Settings and allow it.</div>
      <button className="secondary-btn" onClick={() => onNavigate('setup')}>Open Settings</button></div>}

    {(creating || (rounds && rounds.length === 0)) && <form className="nb-card ut-form" onSubmit={e => { e.preventDefault(); void createRound() }}>
      <h3>Start a UAT round</h3>
      <label className="field"><span>Round name</span><input required maxLength={200} placeholder="Release 2 acceptance" value={newTitle} onChange={e => setNewTitle(e.target.value)} /></label>
      <div className="ut-actions"><button className="primary-btn" disabled={busy}>Create round</button>
        {rounds && rounds.length > 0 && <button type="button" className="secondary-btn" onClick={() => setCreating(false)}>Cancel</button>}</div>
    </form>}

    {rounds && rounds.length > 1 && <label className="findings-source">Round
      <select value={roundId} onChange={e => setRoundId(e.target.value)}>{rounds.map(r => <option key={r.id} value={r.id}>{r.title}</option>)}</select></label>}

    {round && counts && setup && <>
      <section className="nb-card uat-summary">
        <div className="ut-head">
          <div><h3>{round.title}</h3><small className="muted">{[round.environment || 'No test website chosen', STATUS_LABELS[round.status] || round.status, round.settings.basis].filter(Boolean).join(' · ')}</small></div>
          <div className="ut-actions">
            {running ? <>
              <button className="secondary-btn" disabled={busy || round.progress?.pausing} onClick={() => void act(() => send(`${base}/stop`, 'POST', { pause: true }))}>{round.progress?.pausing ? 'Pausing…' : 'Pause'}</button>
              <button className="reject-btn" disabled={busy || round.progress?.stopping} onClick={() => void act(() => send(`${base}/stop`, 'POST', { pause: false }))}>{round.progress?.stopping ? 'Stopping…' : 'Stop'}</button>
            </> : <>
              {waiting > 0 && next?.work !== 'run' && <button className="secondary-btn" disabled={busy} onClick={() => void run('pending')}>{counts.done ? `Resume ${waiting} checks` : `Run ${waiting} approved checks`}</button>}
              {checks.some(c => c.run_status === 'done' && (c.review.result === 'fail' || c.review.result === 'blocked' || c.run.status === 'FAIL' || c.run.status === 'BLOCKED')) && <button className="secondary-btn" disabled={busy} onClick={() => void run('failed')}>Rerun failed and blocked</button>}
              {counts.done > 0 && <Menu label="More" disabled={busy} items={[
                { label: 'Run all again', hint: 'Replaces the results in this round', onPick: () => { if (window.confirm('Run every approved check again? Current results and reviews in this round will be replaced.')) void run('all') } },
                { label: 'Copy for retest', hint: 'A new round with the same checks', onPick: () => void copyRound() },
              ]} />}
              <button className={cx('secondary-btn', step === 'setup' && 'is-active')} aria-pressed={step === 'setup'} onClick={() => setTab(step === 'setup' ? 'checks' : 'roles')}><Settings2 size={14} />Setup</button>
            </>}
          </div>
        </div>
        {running && round.progress && <div className="ut-progress" role="status">
          <div className="ut-bar"><i style={{ width: `${Math.round(round.progress.done * 100 / Math.max(1, round.progress.total))}%` }} /></div>
          <span>{round.progress.done} of {round.progress.total} done{round.progress.current ? ` · Now: ${round.progress.current}` : ''}</span>
        </div>}
        {!running && round.last_run && <small className="muted">Last run: {round.last_run.detail}</small>}
        {round.status === 'interrupted' && <div className="warn-box">PIOS stopped while this round was running. Finished checks are kept; resume to run the rest.</div>}
        <div className="uat-tiles">
          <button className="uat-tile" onClick={() => showChecks({})}><b>{counts.total}</b><span>Checks</span></button>
          <button className="uat-tile" onClick={() => showChecks({ state: 'approved' })}><b>{counts.approved}</b><span>Approved</span></button>
          <button className="uat-tile uat-improve" onClick={() => { setReviewAll(false); setTab('review') }}><b>{counts.needs_review}</b><span>Need review</span></button>
          {RESULTS.filter(r => counts[r] > 0 || r === 'pass' || r === 'fail').map(r =>
            <button key={r} className={`uat-tile uat-${r}`} onClick={() => showChecks({ state: r })}><b>{counts[r]}</b><span>{RESULT_LABELS[r]}</span></button>)}
        </div>
        {next && <div className="ut-next"><span><b>Next:</b> {next.text}</span>
          <button className="primary-btn" disabled={busy} onClick={doNext}>{next.button}<ArrowRight size={14} /></button></div>}
      </section>

      <StepBar tab={tab} round={round} prepared={prepared} onStep={goStep} />
      {STEP_TABS[step].length > 1 && <div className="findings-tabs" role="tablist">{STEP_TABS[step].map(([id, label]) =>
        <button key={id} role="tab" aria-selected={tab === id} className={cx('flow-chip', tab === id && 'active')} onClick={() => setTab(id)}>
          {tabDone(id, prepared) && <CheckIcon size={12} aria-label="Done" />}{label}{id === 'review' && counts.needs_review ? ` (${counts.needs_review})` : ''}</button>)}</div>}

      {tab === 'plan' && <PlanPanel key={round.id} projectId={projectId} base={base} setup={setup} notify={notify} onTab={setTab} onChange={loadPrepared} />}
      {tab === 'map' && <SiteMapPanel key={round.id} base={base} round={round} setup={setup} notify={notify} onTab={setTab} onChange={loadPrepared} />}
      {tab === 'roles' && <RolesPanel base={root} setup={setup} notify={notify} onOpenSetup={() => onNavigate('setup')} onChange={async () => { await loadSetup(); await refresh() }} />}
      {tab === 'settings' && <SettingsPanel key={round.id} base={base} round={round} envs={envs} notify={notify} onChange={refresh} onDeleted={() => { setRoundId(''); setTab('checks'); void loadRounds() }} />}

      {tab === 'checks' && <>
        <input ref={importPicker} type="file" hidden accept=".json" aria-label="Checks file" onChange={e => {
          const f = e.target.files?.[0]; e.target.value = ''
          if (f) void act(async () => { const r = await upload<{ imported: number }>(`${base}/checks/import`, f); notify(`Imported ${r.imported} checks.`) })
        }} />
        {form && <div className="ut-form-box" ref={formBox}>
          {form.kind === 'build' && <BuildPanel key={(form.kinds || []).join()} base={base} initial={form.kinds} disabled={running} notify={notify} onDone={refresh} onClose={() => setForm(null)} onTab={setTab} />}
          {form.kind === 'source' && <SourcePicker projectId={projectId} base={base} setup={setup} busy={busy} act={act} onClose={() => setForm(null)} />}
          {form.kind === 'edit' && <CheckEditor key={form.current?.id || 'new'} initial={form.initial} current={form.current} setup={setup} round={round} busy={busy} onSave={v => void saveCheck(v)} onCancel={() => setForm(null)} />}
          {form.kind === 'approve' && <ApprovePanel list={form.list} confirm={confirmWrites} setConfirm={setConfirmWrites} busy={busy} onApprove={() => void approve(form.list)} onCancel={() => setForm(null)} />}
          {form.kind === 'copy' && <CopyRoles check={form.check} setup={setup} busy={busy} onCancel={() => setForm(null)} onCopy={async roles => {
            if (await act(() => send(`${base}/checks/${form.check.id}/copy-roles`, 'POST', { roles }), 'Copied to the chosen roles.')) setForm(null)
          }} />}
        </div>}
        <div className="ut-list-view" hidden={Boolean(form)}>
          <ChecksPanel checks={checks} filter={filter} setFilter={setFilter} picked={picked} setPicked={setPicked} open={open} setOpen={setOpen} running={running} busy={busy} manyRoles={setup.roles.length > 1} on={{
            build: () => setForm({ kind: 'build' }),
            write: () => setForm({ kind: 'edit', initial: blankCheck(setup.roles[0]?.name || '') }),
            copyFrom: () => setForm({ kind: 'source' }),
            importFile: () => importPicker.current?.click(),
            exportFile: () => { downloadFile(`${base}/checks/export`, 'uat-checks.json').catch(err => notify(message(err, 'Export failed'), 'error')) },
            approve: startApprove,
            run: ids => void run('selected', ids),
            unapprove: ids => void act(() => send(`${base}/checks/unapprove`, 'POST', { ids }), 'Returned to draft.'),
            edit: c => setForm({ kind: 'edit', initial: toInput(c.definition), current: c }),
            duplicate: c => setForm({ kind: 'edit', initial: { ...toInput(c.definition), title: `${c.definition.title} (copy)`, group: '', source_key: '' } }),
            copyRoles: c => setForm({ kind: 'copy', check: c }),
            remove: c => { if (window.confirm(`Delete ${c.ref}?`)) void act(() => send(`${base}/checks/${c.id}`, 'DELETE'), 'Check deleted.') },
            result: c => showResult(c.id),
          }} />
        </div>
      </>}

      {tab === 'review' && <>
        <div className="ut-actions">
          <label className="flow-toggle"><input type="checkbox" checked={reviewAll} onChange={e => { setReviewAll(e.target.checked); setReviewId('') }} /><span>Show checks that already have a result</span></label>
          {!reviewAll && reviewQueue.length > 1 && <BulkReview list={reviewQueue} busy={busy || running} onApply={(ids, result, severity) =>
            void act(() => send(`${base}/checks/review`, 'POST', { ids, result, severity }), `Reviewed ${ids.length} checks.`)} />}
        </div>
        {!reviewing ? <div className="empty-box">{counts.done ? 'Every finished check has a result.' : 'Run the round first. Results appear here as checks finish.'}</div> : <div className="ut-review-layout">
          <ul className="ut-queue">{reviewQueue.slice(0, 300).map(c => <li key={c.id}>
            <button className={cx(c.id === reviewing.id && 'active')} onClick={() => setReviewId(c.id)}>
              <small>{c.ref} · {c.definition.role || c.definition.module}</small><span>{c.definition.title}</span><ResultBadge check={c} /></button></li>)}</ul>
          <section className="nb-card ut-form">
            <h3>{reviewing.ref} {reviewing.definition.title}</h3>
            <small className="muted">{[reviewing.definition.module, reviewing.definition.role, reviewing.definition.type].filter(Boolean).join(' · ')}</small>
            <ReviewPanel base={base} check={reviewing} notify={notify} onSaved={refresh} onNext={() => {
              const i = reviewQueue.findIndex(c => c.id === reviewing.id)
              setReviewId(reviewQueue[i + 1]?.id || '')
            }} />
          </section>
        </div>}
      </>}

      {tab === 'coverage' && <>
        <CoveragePanel key={round.id} base={base} stamp={`${counts.total}-${counts.done}-${counts.needs_review}`} notify={notify} onMap={() => setTab('map')}
          onSearch={ref => showChecks({ search: ref })} />
        <h3>Workflow file</h3>
        <div className="ut-actions">
          <input ref={flowPicker} type="file" hidden accept=".xlsx,.xlsm,.csv" aria-label="Workflow file" onChange={e => {
            const f = e.target.files?.[0]; e.target.value = ''
            if (f) void act(async () => { const r = await upload<{ steps: number }>(`${base}/workflow`, f); notify(`Loaded ${r.steps} workflow steps.`) })
          }} />
          <button className="secondary-btn" disabled={running || busy} onClick={() => flowPicker.current?.click()}>{round.coverage.length ? 'Replace workflow file' : 'Load workflow file'}</button>
          {round.coverage.length > 0 && <span className="muted">{round.coverage.filter(s => s.state === 'done').length} of {round.coverage.length} steps done</span>}
        </div>
        {round.coverage.length === 0 ? <div className="empty-box">Load your workflow workbook (.xlsx or .csv) with a Step column and an Action column. Then link each check to the step it covers.</div>
          : <section className="nb-card uat-table-wrap"><table className="uat-table">
            <thead><tr><th>Module</th><th>Step</th><th>Status</th><th>Note</th><th /></tr></thead>
            <tbody>{round.coverage.map((s, i) => {
              const src = round.settings.coverage[i]
              return <tr key={i}><td>{s.module}</td><td>{s.step}. {s.action}</td>
                <td><span className={`status-badge ${COVERAGE_TONES[s.state]}`}>{COVERAGE_LABELS[s.state]}</span></td><td>{s.note}</td>
                <td><button className="uat-cell" disabled={running} onClick={() => {
                  const match = setup.roles.find(r => src?.who.toLowerCase().includes(r.name.toLowerCase()))
                  setForm({ kind: 'edit', initial: { ...blankCheck(match?.name || ''), title: s.action.slice(0, 300), module: s.module.slice(0, 120),
                    expected: src?.done_when || '', workflow_module: s.module, workflow_step: s.step } })
                  setTab('checks')
                }}>Add check</button></td></tr>
            })}</tbody></table></section>}
      </>}

      {tab === 'access' && <AccessPanel key={round.id} base={base} running={running} notify={notify} onMap={() => setTab('map')}
        onCreate={() => { setForm({ kind: 'build', kinds: ['access'] }); setTab('checks') }} onChange={loadPrepared}
        onOpenCheck={(id, done) => { if (done) showResult(id); else showChecks({ search: checks.find(c => c.id === id)?.ref || '' }, id) }} />}
      {tab === 'access' && round.access.length > 0 && <><h3>The same check across roles</h3>
        <section className="nb-card uat-table-wrap"><table className="uat-table">
          <thead><tr><th>Check</th>{setup.roles.map(r => <th key={r.name}>{r.name}</th>)}</tr></thead>
          <tbody>{round.access.map(row => <tr key={row.group}><td>{row.title}<br /><small className="muted">{row.module}</small></td>
            {setup.roles.map(r => {
              const cell = row.roles[r.name]
              return <td key={r.name}>{cell ? <button className="uat-cell" onClick={() => { if (cell.run_status === 'done') showResult(cell.check_id); else showChecks({ search: checks.find(c => c.id === cell.check_id)?.ref || '' }, cell.check_id) }}>
                {cell.access === 'allowed' ? 'Allowed' : cell.access === 'denied' ? 'Not allowed' : 'Same check'}<br />
                <span className={`status-badge ${cell.result ? RESULT_TONES[cell.result] : 'muted'}`}>{cell.result ? RESULT_LABELS[cell.result] : cell.run_status === 'done' ? 'Needs review' : 'Not run'}</span>
              </button> : '—'}</td>
            })}</tr>)}</tbody></table></section></>}

      {tab === 'reports' && <ReportsPanel key={round.id} projectId={projectId} base={base} round={round} rounds={rounds || []} busy={busy} act={act} notify={notify}
        onOpen={id => { openUatWith({ round: id }); onNavigate('uat') }} />}
    </>}
  </div>
}

function ApprovePanel({ list, confirm, setConfirm, busy, onApprove, onCancel }: {
  list: Check[]; confirm: boolean; setConfirm: (v: boolean) => void; busy: boolean; onApprove: () => void; onCancel: () => void
}) {
  const ready = list.filter(c => !c.approval_problem)
  const blocked = list.filter(c => c.approval_problem)
  const writes = ready.filter(c => c.definition.writes_data)
  return <section className="nb-card ut-form" aria-label="Approve checks">
    <h3>Approve {ready.length} checks</h3>
    <p className="muted">Approved checks run exactly as written. Any later edit returns them to draft.</p>
    {blocked.length > 0 && <div className="warn-box"><b>{blocked.length} cannot be approved yet</b>
      <ul className="uat-lines">{blocked.slice(0, 8).map(c => <li key={c.id}>{c.ref}: {c.approval_problem}</li>)}</ul></div>}
    {writes.length > 0 && <>
      <b className="uat-label">Data these checks change</b>
      <ul className="uat-lines ut-scroll">{writes.map(c => <li key={c.id}><b>{c.ref}</b> {c.definition.data_changes.join('; ')}
        {c.definition.linked_creates && ' · may create records linked to this round\'s test records'}
        {c.definition.write_exceptions.map((x, i) => <div key={i} className="ut-problem">Exception: {x.method} {x.path} as {x.role} ({x.reason})</div>)}</li>)}</ul>
      <label className="flow-toggle"><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} /><span>I confirm these data changes on the test website</span></label>
    </>}
    <div className="ut-actions">
      <button className="approve-btn" disabled={busy || !ready.length || (writes.length > 0 && !confirm)} onClick={onApprove}>Approve {ready.length}</button>
      <button className="secondary-btn" onClick={onCancel}>Cancel</button>
    </div>
  </section>
}

function CopyRoles({ check, setup, busy, onCopy, onCancel }: {
  check: Check; setup: Setup; busy: boolean; onCopy: (roles: Array<{ role: string; access: string; steps: string | null }>) => void; onCancel: () => void
}) {
  const others = setup.roles.filter(r => r.name !== check.definition.role)
  const [rows, setRows] = useState<Record<string, { access: string; steps: string }>>({})
  return <section className="nb-card ut-form">
    <h3>Copy {check.ref} to other roles</h3>
    {others.map(r => {
      const row = rows[r.name]
      return <div key={r.name} className="ut-copy">
        <label className="flow-toggle"><input type="checkbox" checked={Boolean(row)} onChange={e => setRows(prev => {
          const next = { ...prev }; if (e.target.checked) next[r.name] = { access: '', steps: '' }; else delete next[r.name]; return next
        })} /><span>{r.name}</span></label>
        {row && <>
          <select aria-label={`Expected access for ${r.name}`} value={row.access} onChange={e => setRows({ ...rows, [r.name]: { ...row, access: e.target.value } })}>
            <option value="">Same check</option><option value="allowed">Should be allowed</option><option value="denied">Should not be allowed</option></select>
          <textarea className="ut-steps" rows={3} aria-label={`Different steps for ${r.name}`} placeholder="Different steps for this role (optional)" value={row.steps}
            onChange={e => setRows({ ...rows, [r.name]: { ...row, steps: e.target.value } })} />
        </>}
      </div>
    })}
    <div className="ut-actions">
      <button className="primary-btn" disabled={busy || !Object.keys(rows).length} onClick={() => onCopy(Object.entries(rows).map(([role, v]) => ({ role, access: v.access, steps: v.steps.trim() || null })))}>Copy</button>
      <button className="secondary-btn" onClick={onCancel}>Cancel</button>
    </div>
  </section>
}

function SourcePicker({ projectId, base, setup, busy, act, onClose }: {
  projectId: string; base: string; setup: Setup; busy: boolean; act: (w: () => Promise<unknown>, done?: string) => Promise<boolean>; onClose: () => void
}) {
  const [kind, setKind] = useState<'flow' | 'test_case'>('flow')
  const [items, setItems] = useState<Array<{ id: string; title: string }> | null>(null)
  const [id, setId] = useState('')
  const [module, setModule] = useState('General')
  const [role, setRole] = useState(setup.roles[0]?.name || '')
  useEffect(() => {
    setItems(null); setId('')
    const path = kind === 'flow' ? `/projects/${projectId}/scenario-plans` : `/projects/${projectId}/test-cases?compact=true`
    request<Array<{ id: string; title: string; hidden?: boolean; invalid?: boolean; approval_status?: string }>>(path)
      .then(rows => setItems(rows.filter(r => kind === 'flow' ? !r.hidden && !r.invalid : r.approval_status === 'approved')))
      .catch(() => setItems([]))
  }, [kind, projectId])
  return <form className="nb-card ut-form" onSubmit={async e => {
    e.preventDefault()
    if (await act(() => send(`${base}/checks/from-source`, 'POST', { kind, source_id: id, module, role }), 'Check added as a draft.')) onClose()
  }}>
    <h3>Copy from a flow or test case</h3>
    <p className="muted">To record steps, record a flow in End-to-End Flows and copy it here.</p>
    <div className="ut-grid">
      <label className="field"><span>From</span><select value={kind} onChange={e => setKind(e.target.value as 'flow' | 'test_case')}><option value="flow">End-to-end flow</option><option value="test_case">Approved test case</option></select></label>
      <label className="field"><span>{kind === 'flow' ? 'Flow' : 'Test case'}</span><select required value={id} onChange={e => setId(e.target.value)}>
        <option value="">{items === null ? 'Loading…' : items.length ? 'Choose' : 'None available'}</option>
        {(items || []).map(i => <option key={i.id} value={i.id}>{i.title}</option>)}</select></label>
      <label className="field"><span>Module</span><input required value={module} onChange={e => setModule(e.target.value)} /></label>
      <label className="field"><span>Role</span><select value={role} onChange={e => setRole(e.target.value)}><option value="">No role</option>{setup.roles.map(r => <option key={r.name}>{r.name}</option>)}</select></label>
    </div>
    <div className="ut-actions"><button className="primary-btn" disabled={busy || !id}>Add as draft</button><button type="button" className="secondary-btn" onClick={onClose}>Cancel</button></div>
  </form>
}

function BulkReview({ list, busy, onApply }: { list: Check[]; busy: boolean; onApply: (ids: string[], result: UatResult, severity: Severity | null) => void }) {
  const failed = list.filter(c => c.run.status === 'FAIL')
  const passed = list.filter(c => c.run.status === 'PASS')
  return <>
    {passed.length > 0 && <button className="approve-btn" disabled={busy} onClick={() => { if (window.confirm(`Mark ${passed.length} checks that ran without errors as passed?`)) onApply(passed.map(c => c.id), 'pass', null) }}>Pass {passed.length} that ran cleanly</button>}
    {failed.length > 0 && <button className="reject-btn" disabled={busy} onClick={() => { if (window.confirm(`Mark ${failed.length} checks whose automatic checks failed as failed?`)) onApply(failed.map(c => c.id), 'fail', 'medium') }}>Fail {failed.length} with failed checks</button>}
  </>
}

type Change = { ref: string; title: string; module: string; role: string; before: UatResult | null; after: UatResult | null }

function ReportsPanel({ projectId, base, round, rounds, busy, act, notify, onOpen }: {
  projectId: string; base: string; round: RoundDetail; rounds: TestRound[]; busy: boolean; notify: (t: string, k?: 'success' | 'error') => void
  act: (w: () => Promise<unknown>, done?: string) => Promise<boolean>; onOpen: (id: string) => void
}) {
  const [others, setOthers] = useState<UatRound[]>([])
  const siblings = rounds.filter(r => r.id !== round.id && r.counts.done > r.counts.needs_review)
  const [against, setAgainst] = useState(siblings.some(r => r.id === round.retest_of) ? `round:${round.retest_of}` : '')
  const [diff, setDiff] = useState<Record<string, Change[] | string> | null>(null)
  useEffect(() => { request<UatRound[]>(`/projects/${projectId}/uat`).then(setOthers).catch(() => setOthers([])) }, [projectId, round.published_round_id])
  const reviewed = round.counts.done - round.counts.needs_review
  const running = round.status === 'running'
  const get = (kind: string) => downloadFile(`${base}/report/${kind}`, `${kind}.docx`).catch(err => notify(message(err, 'Could not build the report'), 'error'))
  const groups: Array<[string, string]> = [['fixed', 'Fixed'], ['new_failures', 'New failures'], ['still_failing', 'Still failing'], ['added', 'Added'], ['removed', 'Removed']]

  return <>
    <section className="nb-card ut-form">
      <h3>Publish to UAT Results</h3>
      <p className="muted">Publishing adds this round to UAT Results and the Dashboard, and sends failures and improvements to Findings.</p>
      {round.counts.needs_review > 0 && <div className="warn-box">Review the remaining {round.counts.needs_review} checks before publishing.</div>}
      <div className="ut-actions">
        <button className="primary-btn" disabled={busy || running || !reviewed || round.counts.needs_review > 0} onClick={() => void act(() => send(`${base}/publish`, 'POST'), 'Published to UAT Results.')}>
          {round.published_round_id ? 'Publish a new version' : 'Publish'}</button>
        {round.published_round_id && <button className="secondary-btn" onClick={() => onOpen(round.published_round_id!)}>Open in UAT Results</button>}
      </div>
    </section>
    <section className="nb-card ut-form">
      <h3>Reports</h3>
      <div className="ut-actions">
        <button className="secondary-btn" disabled={!reviewed} onClick={() => void get('validation')}>Validation report (Word)</button>
        <button className="secondary-btn" disabled={!reviewed} onClick={() => void get('actions')}>Developer action report (Word)</button>
      </div>
      {!reviewed && <small className="muted">Reports are available once checks have results.</small>}
    </section>
    <section className="nb-card ut-form">
      <h3>Compare with another round</h3>
      <p className="muted">See what a retest fixed and what it broke.</p>
      {others.length + siblings.length === 0 ? <p className="muted">No other round with results yet.</p> : <div className="uat-filters">
        <select aria-label="Round to compare with" value={against} onChange={e => setAgainst(e.target.value)}>
          <option value="">Choose a round</option>
          {siblings.length > 0 && <optgroup label="UAT Testing rounds">{siblings.map(r => <option key={r.id} value={`round:${r.id}`}>{r.title}{r.id === round.retest_of ? ' (this round retests it)' : ''}</option>)}</optgroup>}
          {others.length > 0 && <optgroup label="UAT Results">{others.map(o => <option key={o.id} value={o.id}>{o.title}</option>)}</optgroup>}</select>
        <button className="secondary-btn" disabled={!against || !reviewed} onClick={() => request<Record<string, Change[] | string>>(against.startsWith('round:') ? `${base}/compare-round/${against.slice(6)}` : `${base}/compare/${against}`).then(setDiff).catch(err => notify(message(err, 'Could not compare'), 'error'))}>Compare</button>
      </div>}
      {diff && groups.map(([k, label]) => {
        const rows = diff[k] as Change[]
        return <details key={k} className="ut-help" open={rows.length > 0 && k !== 'added' && k !== 'removed'}><summary>{label} ({rows.length})</summary>
          <ul className="uat-lines">{rows.slice(0, 100).map((r, i) => <li key={i}>{r.ref} {r.title} <small className="muted">{[r.module, r.role].filter(Boolean).join(' · ')}</small></li>)}</ul></details>
      })}
    </section>
    <section className="nb-card ut-form">
      <h3>Test records created ({round.records.length})</h3>
      {round.record_name && <small className="muted">Record name for this round: {round.record_name}</small>}
      {round.records.length ? <ul className="uat-lines ut-scroll">{round.records.map(r => <li key={r.id}>{r.module}: {r.name}</li>)}</ul> : <p className="muted">None yet.</p>}
    </section>
  </>
}
