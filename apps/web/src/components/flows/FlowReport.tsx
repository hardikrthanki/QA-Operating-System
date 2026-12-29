import { useState } from 'react'
import { Copy, Play, ShieldCheck, Wrench } from 'lucide-react'
import { API, request } from '../../lib/api'
import { cx, resultLabel, resultTone } from '../../lib/ui'
import { seconds, showValue, type CheckResult, type Finding, type FlowRun, type PlanDetail, type Repair, type RunReport, type RunSafety, type ShotItem, type StepResult } from './types'

// Runner housekeeping that passes on almost every screen; shown only in Technical details unless it failed.
const HOUSEKEEPING = /^(HTTP status below|No server errors|No save request was refused|Does not show ")/

function shownChecks(step: StepResult) {
  return step.checks.filter(check => !HOUSEKEEPING.test(check.label) || check.result !== 'PASS')
}

function reportChecks(steps: StepResult[] = []) {
  return steps.flatMap(step => shownChecks(step).map(check => ({ step, check })))
}

function checkLine(check: CheckResult): string {
  if (check.rule) return `expected ${showValue(check.expected)}${check.tolerance ? ` ±${check.tolerance}` : ''}, actual ${showValue(check.actual)} · rule ${check.rule}${check.source ? ` (${check.source})` : ' (no source)'}`
  if (check.expected !== undefined && check.expected !== null) return `expected ${showValue(check.expected)}, actual ${showValue(check.actual)}`
  return check.detail || ''
}

function shotUrl(projectId: string, runId: string, file: string) {
  return `${API}/projects/${projectId}/scenario-plans/runs/${runId}/screenshots/${file}`
}

function signInText(run: FlowRun): string | null {
  if (run.login_role) return `signed in as ${run.login_role}`
  if (run.demo_account) return `demo account ${run.demo_account}`
  if (run.saved_sign_in === true) return 'saved sign-in'
  if (run.saved_sign_in === false) return 'no sign-in'
  return null
}

function stepSummary(checks: CheckResult[]): string {
  const counted = checks.filter(check => check.result !== 'INFO')
  const failed = counted.filter(check => check.result === 'FAIL').length
  const open = counted.filter(check => !['PASS', 'FAIL'].includes(check.result)).length
  const notes = checks.length - counted.length
  return [
    failed ? `${failed} failed` : `${counted.length - open} of ${counted.length} passed`,
    open ? `${open} not verified` : '',
    notes ? plural(notes, 'note') : '',
  ].filter(Boolean).join(' · ')
}

function StepCards({ steps, shots, projectId, runId }: { steps: StepResult[]; shots: ShotItem[]; projectId: string; runId: string }) {
  return <div className="flow-steps">
    {steps.map(step => {
      const checks = shownChecks(step)
      const shot = shots.find(item => item.file.endsWith(`step-${step.index}.png`))
      return <details key={step.index} className={cx('flow-step', `tone-${resultTone(step.status)}`)} open={step.status !== 'PASS'}>
        <summary>
          <span className="flow-step-num">{step.index}</span>
          <span className="flow-step-name"><strong>{step.name}</strong><small className="muted">{step.path}{step.duration_ms ? ` · ${seconds(step.duration_ms)}` : ''}</small></span>
          <small className="muted flow-step-sum">{step.duration_ms == null && !step.checks.length ? 'not run' : stepSummary(checks)}</small>
          <span className={cx('badge', resultTone(step.status))}>{resultLabel(step.status)}</span>
        </summary>
        {step.error && <p className="flow-step-error">{step.error}</p>}
        {checks.length > 0 && <ul className="flow-step-checks">
          {checks.map((check, i) => <li key={i} className={cx(`r-${check.result.toLowerCase()}`)}>
            <span className={cx('badge', resultTone(check.result))}>{resultLabel(check.result)}</span>
            <div><span>{check.label}</span>{checkLine(check) && <small className="muted">{checkLine(check)}</small>}</div>
          </li>)}
        </ul>}
        {shot && <a className="flow-step-shot" target="_blank" rel="noreferrer" href={shotUrl(projectId, runId, shot.file)}>
          <img src={shotUrl(projectId, runId, shot.file)} alt={`Screenshot after ${step.name}`} loading="lazy" /></a>}
      </details>
    })}
  </div>
}

function developerText(title: string, run: FlowRun): string {
  const findings = run.usability?.findings || []
  return [
    `Flow: ${title}`, `Result: ${resultLabel(run.result)}`,
    'Measured from an automated run (agent actions and run time), not from real users.', '',
    ...findings.flatMap(item => [
      `[${item.kind === 'observed' ? 'Observed in run' : 'Suggestion'} · ${item.impact} impact] ${item.title}`,
      `  Evidence: ${item.evidence} (steps ${item.steps.join(', ')})`,
      `  Proposed change: ${item.improvement}`,
      `  Potential benefit: ${item.benefit} · Confidence: ${item.confidence}${item.caution ? ` · ${item.caution}` : ''}`, '',
    ]),
  ].join('\n')
}

function signedSeconds(ms: number): string {
  return `${ms > 0 ? '+' : ms < 0 ? '−' : '±'}${seconds(Math.abs(ms))}`
}

function plural(count: number, word: string) {
  return `${count} ${word}${count === 1 ? '' : 's'}`
}

function host(url: string | null) {
  try { return url ? new URL(url).host : '' } catch { return url || '' }
}

function SafetyLine({ safety, environment }: { safety?: RunSafety; environment?: string }) {
  if (!safety) return <p className="flow-run-safety muted"><ShieldCheck size={14} /> Ran on {environment || 'the selected environment'}. Write activity was not recorded for this run (it ran before PIOS kept it).</p>
  const net = safety.network
  const where = `${safety.environment}${safety.base_url ? ` (${host(safety.base_url)})` : ''}`
  const setting = `allowlisted, not marked production${safety.sandbox ? ', marked as a QA-TEST sandbox' : ''}`
  let writes: string
  if (!net) writes = 'Write activity was not measured: the run stopped before the browser started.'
  else if (net.allowed_writes === 0) writes = `No save requests reached the app${net.blocked_writes ? `; ${plural(net.blocked_writes, 'save request')} blocked` : ''}.`
  else writes = `${plural(net.allowed_writes, 'save request')} reached the app, each marked QA-TEST or sent to an approved sandbox${net.blocked_writes + net.blocked_unmarked ? `; ${net.blocked_writes + net.blocked_unmarked} blocked` : ''}.`
  return <details className="flow-run-safety">
    <summary><ShieldCheck size={14} /> Ran on {where} — {setting}. {writes}</summary>
    <ul>
      <li>Environment settings were checked before the run started. Whether the site really is a test system is the person's setting in Settings; PIOS cannot verify it.</li>
      {net && <li>Request guard: {net.allowed_writes} save request(s) let through, {net.blocked_writes} blocked outside save steps, {net.blocked_unmarked} blocked for missing a QA-TEST marker, {net.blocked_offsite} request(s) to other sites blocked{net.sign_in_writes ? `, ${net.sign_in_writes} during sign-in` : ''}.</li>}
      {net && net.allowed_write_urls.length > 0 && <li>Save requests let through: {net.allowed_write_urls.join(' · ')}</li>}
    </ul>
  </details>
}

function FindingBody({ item }: { item: Finding }) {
  return item.kind === 'observed' ? <div className="flow-finding-cols">
    <div className="observed"><h4>Seen in this run</h4><p>{item.evidence}</p></div>
    <div className="improve"><h4>Suggested change</h4><p>{item.improvement}</p></div>
  </div> : <p>{item.evidence} {item.improvement}</p>
}

function RunSection({ run, projectId, runId, title, environment, showTitle = true, onRunAgain, onOpenPlan, notify }: {
  run: FlowRun
  projectId: string
  runId: string
  title: string
  environment?: string
  showTitle?: boolean
  onRunAgain?: () => void
  onOpenPlan?: (planId: string) => void
  notify: (text: string, kind?: 'success' | 'error') => void
}) {
  const [fixing, setFixing] = useState(false)
  const [decided, setDecided] = useState<Record<string, 'read' | 'ignore'>>({})
  const since = run.since_last_run
  const repairs = run.repairs || []

  async function classify(requestLine: string, decision: 'read' | 'ignore') {
    try {
      await request(`/projects/${projectId}/test-profile/request-rules`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request: requestLine, decision }),
      })
      setDecided(current => ({ ...current, [requestLine]: decision }))
      notify(decision === 'read' ? 'Saved: PIOS lets this request through from now on.' : 'Saved: this request stays blocked and is no longer reported.')
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not save the choice', 'error')
    }
  }

  async function applyFix(repair: Repair) {
    if (!run.plan_id || !repair.replacement) return
    setFixing(true)
    try {
      const fixed = await request<PlanDetail>(`/projects/${projectId}/scenario-plans/${run.plan_id}/repair`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ missing: repair.missing, replacement: repair.replacement, kind: repair.kind }),
      })
      notify('Fix saved as a new draft. Review and approve it; the approved flow is unchanged.')
      onOpenPlan?.(fixed.id)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not apply the fix', 'error')
    } finally { setFixing(false) }
  }

  function copyForDevelopers() {
    void navigator.clipboard.writeText(developerText(title, run)).then(() => notify('Copied for developers.'), () => notify('Could not copy.', 'error'))
  }

  const steps = run.steps || []
  const usability = run.usability
  const business = reportChecks(steps)
  const counted = business.filter(item => item.check.result !== 'INFO')
  const passed = counted.filter(item => item.check.result === 'PASS').length
  const notVerified = counted.filter(item => item.check.result !== 'PASS' && item.check.result !== 'FAIL')
  const failed = counted.filter(item => item.check.result === 'FAIL')
  const notes = business.filter(item => item.check.result === 'INFO')
  const ranSteps = steps.filter(step => step.duration_ms != null || step.checks.length).length
  const blockedRequests = [...new Set(steps.flatMap(step => step.checks.flatMap(check => check.blocked || [])))]
  const duration = steps.reduce((sum, step) => sum + (step.duration_ms || 0), 0)
  const journey = usability?.journey || steps.map(step => ({ index: step.index, name: step.name, path: step.path, status: step.status, duration_ms: step.duration_ms, actions: 0, friction: false }))
  const findings = usability?.findings || []
  const observed = findings.filter(item => item.kind === 'observed')
  const top = observed[0]
  const fix = repairs.find(item => item.replacement)
  const route = journey.filter(step => step.duration_ms != null).map(step => step.path)
    .filter((path, i, all) => i === 0 || path !== all[i - 1])

  const blocked = run.result === 'BLOCKED'
  const topShown = Boolean(top && !fix && !failed.length && !blocked)
  const logLines = (run.log || '').split('\n')
  const blockedAt = logLines.indexOf('Result: BLOCKED')
  const blockedReason = blocked ? (steps.find(step => step.error)?.error || (blockedAt >= 0 ? logLines[blockedAt + 1] : '') || 'See the log in Technical details.') : ''

  const next: string[] = []
  if (fix) next.push(`Use the proposed fix (“${fix.replacement}”), review the new draft and approve it.`)
  if (failed.length) next.push(`Open the screenshot of “${failed[0].step.name}” and compare expected with actual.`)
  if (blocked && !fix) next.push(/sign-in has expired/.test(blockedReason) ? 'Sign in again (Settings → your website → Sign in again), then run again.' : 'Fix what stopped the run (sign-in, environment or test profile), then run it again.')
  if (blockedRequests.length) next.push('Tell PIOS which blocked requests only load data (below), then run again.')
  if (notVerified.length) next.push('Give PIOS a known expected value, or a source for the rule, so the open checks can pass or fail.')
  if (top) next.push('Confirm with a real user that this path is what they do, then share the finding with developers.', 'Re-run after the change and compare.')
  if (notes.length && run.result === 'PASS') next.push(`${plural(notes.length, 'note')} below could not be checked row by row; look at those screenshots once.`)
  if (!next.length && run.result === 'PASS') next.push('Nothing to fix. Re-run this flow after the next release.')
  if (!next.length) next.push('Open Technical details to see what the run recorded.')

  const headline = fix ? `Likely fix: “${fix.missing}” is now “${fix.replacement}”`
    : failed.length ? `${plural(failed.length, 'check')} failed`
    : blocked ? 'The run was stopped before its checks finished'
    : top ? `${plural(observed.length, 'improvement')} found`
    : notVerified.length ? `${plural(notVerified.length, 'check')} could not be verified`
    : run.result !== 'PASS' ? `Result: ${resultLabel(run.result)}`
    : `All ${plural(passed, 'check')} passed on ${plural(ranSteps, 'screen')}${usability ? '; no improvements found' : ''}`
  const signIn = signInText(run)

  return <div className="flow-report-section">
    {showTitle && <h3>{title}</h3>}

    <div className={cx('card flow-headline', `tone-${resultTone(run.result)}`)}>
      <div className="flow-headline-top">
        <span className={cx('badge', resultTone(run.result))}>{resultLabel(run.result)}</span>
        <small className="muted">{counted.length ? `${passed} of ${counted.length} checks passed` : 'No checks recorded'}
          {notes.length ? ` · ${plural(notes.length, 'note')}` : ''}{duration ? ` · ${seconds(duration)}` : ''}{signIn ? ` · ${signIn}` : ''}</small>
        {onRunAgain && <button className="btn btn-ghost btn-sm" onClick={onRunAgain}><Play size={13} /> Run again</button>}
      </div>
      <h2>{headline}</h2>

      {fix && <div className="flow-headline-body">
        <p>In “{fix.step}”, no {fix.kind} named “{fix.missing}” was found; the screen showed “{fix.replacement}”.</p>
        {run.plan_id && <div className="head-actions">
          <button className="btn btn-primary btn-sm" disabled={fixing} onClick={() => void applyFix(fix)}><Wrench size={13} /> Use “{fix.replacement}”</button>
          <small className="muted">Creates a new draft to approve. The approved flow stays unchanged.</small></div>}
      </div>}
      {!fix && failed.length > 0 && <div className="flow-headline-body">
        <p><b>{failed[0].check.label}</b> in “{failed[0].step.name}”: {checkLine(failed[0].check)}</p>
      </div>}
      {!fix && !failed.length && blocked && <div className="flow-headline-body"><p>{blockedReason}</p></div>}
      {topShown && <div className="flow-headline-body">
        <p><b>{top.title}</b></p>
        <FindingBody item={top} />
        <div className="head-actions"><button className="btn btn-ghost btn-sm" onClick={copyForDevelopers}><Copy size={13} /> Copy for developers</button></div>
      </div>}

      <div className="flow-next-short">
        <strong>Next</strong>
        <ol>{next.slice(0, 3).map((text, i) => <li key={i}>{text}</li>)}</ol>
      </div>
    </div>

    {blockedRequests.length > 0 && <div className="card flow-blocked">
      <strong>Requests PIOS blocked</strong>
      <p className="muted">PIOS blocks anything that might save data, so these screens may not have shown their lists or charts.
        If a request only loads data, mark it <b>Only reads data</b>. PIOS cannot tell this by itself; ask a developer if unsure.</p>
      <ul>{blockedRequests.map(line => <li key={line}>
        <code>{line}</code>
        {decided[line] ? <span className="muted">{decided[line] === 'read' ? 'Marked: only reads data' : 'Marked: not needed'}</span> : <span className="flow-blocked-actions">
          <button className="btn btn-ghost btn-sm" onClick={() => void classify(line, 'read')}>Only reads data</button>
          <button className="btn btn-ghost btn-sm" onClick={() => void classify(line, 'ignore')}>Not needed</button>
        </span>}
      </li>)}</ul>
      <small className="muted">Remembered for this project. Run again to apply.</small>
    </div>}

    <SafetyLine safety={run.safety} environment={environment} />

    {since && <div className={cx('flow-since', since.result_changed && 'changed')}>
      <strong>Since the last run</strong>
      <span>{since.result_changed ? <>Result changed from <b>{resultLabel(since.previous_result || '')}</b> to <b>{resultLabel(run.result)}</b></> : <>Same result as last time</>}</span>
      {since.changed_checks.length > 0 && <span>{plural(since.changed_checks.length, 'check')} changed</span>}
      {since.duration_change_ms != null && Math.abs(since.duration_change_ms) >= 500 && <span>Run time {signedSeconds(since.duration_change_ms)}</span>}
      {!since.same_version && <span className="muted">The flow was edited between these runs.</span>}
      {since.changed_checks.length > 0 && <details><summary>Show changed checks</summary><ul>
        {since.changed_checks.map((item, i) => <li key={i}>{item.check}: {resultLabel(item.before)} → {resultLabel(item.after)}</li>)}
      </ul></details>}
    </div>}

    {steps.length > 0 && <section className="flow-checked">
      <div className="flow-checked-head"><h3>What PIOS checked</h3>
        <small className="muted">One card per screen. A <b>Note</b> is something PIOS saw but could not check; it never counts as passed.</small></div>
      <StepCards steps={steps} shots={run.screenshots || []} projectId={projectId} runId={runId} />
    </section>}

    {usability && journey.length > 0 && <details className="card flow-path">
      <summary>
        <span><strong>Agent path</strong> <span className="muted">{route.join(' → ') || 'not run'}</span></span>
        <small className="muted">{usability ? `${plural(usability.summary.actions, 'action')} · ${plural(usability.summary.screens, 'screen')} · ` : ''}run time {duration ? seconds(duration) : '—'}{usability?.summary.wait_ms ? ` (incl. ${seconds(usability.summary.wait_ms)} planned waits)` : ''}</small>
      </summary>
      <ol className="flow-journey">
        {journey.map(step => (
          <li key={step.index} className={cx(step.friction && 'friction', step.status === 'FAIL' && 'failed', step.duration_ms == null && 'skipped')}>
            <small>STEP {step.index}</small>
            <strong>{step.name}</strong>
            <span className="muted">{step.duration_ms == null ? 'not run' : seconds(step.duration_ms)}{step.friction ? ' · potential friction' : ''}{step.status === 'FAIL' ? ' · failed' : ''}</span>
          </li>
        ))}
      </ol>
      <small className="muted">Counts are the automated agent's actions on a test system, not a person's effort.</small>
    </details>}

    {findings.length > (topShown ? 1 : 0) && <details className="card flow-findings">
      <summary><strong>{topShown ? 'All findings' : 'Improvement findings'}</strong> <span className="muted">{observed.length} seen in this run · {findings.length - observed.length} suggestion{findings.length - observed.length === 1 ? '' : 's'}</span></summary>
      <div className="head-actions" style={{ margin: '8px 0' }}><button className="btn btn-ghost btn-sm" onClick={copyForDevelopers}><Copy size={13} /> Copy for developers</button></div>
      {findings.map((item, i) => <div key={i} className="flow-finding">
        <div className="flow-finding-head"><strong>{item.title}</strong>
          <span className={cx('badge', item.kind === 'observed' ? 'warning' : 'muted')}>{item.kind === 'observed' ? 'Seen in run' : 'Suggestion'}</span></div>
        <FindingBody item={item} />
        <small className="muted">Steps {item.steps.join(', ')} · {item.impact} impact · confidence {item.confidence} · potential benefit: {item.benefit}{item.caution ? ` · ${item.caution}` : ''}</small>
      </div>)}
    </details>}

    {repairs.length > 1 && <details className="card">
      <summary><strong>Other missing controls</strong></summary>
      {repairs.filter(item => item !== fix).map((repair, i) => <div key={i} className="flow-repair-item">
        <p>In “{repair.step}”, no {repair.kind} named “{repair.missing}”.{repair.replacement ? ` Closest on screen: “${repair.replacement}”.` : ''}</p>
        {repair.replacement && run.plan_id && <button className="btn btn-ghost btn-sm" disabled={fixing} onClick={() => void applyFix(repair)}>Use “{repair.replacement}”</button>}
      </div>)}
    </details>}

    {usability && <small className="muted">Improvement findings never change the check results.</small>}

    {usability && <details className="card"><summary><strong>What this review can and cannot show</strong></summary>
      <ul className="flow-guarantees">{usability.boundaries.map((line, i) => <li key={i}>{line}</li>)}</ul></details>}

    <details className="card flow-tech">
      <summary>Technical details: every check, screenshots and log</summary>
      {(run.screenshots || []).length > 0 && <div className="head-actions" style={{ flexWrap: 'wrap', margin: '10px 0' }}>
        {(run.screenshots || []).map((shot, i) => <a key={i} className="btn btn-ghost btn-sm" target="_blank" rel="noreferrer" href={shotUrl(projectId, runId, shot.file)}>{shot.label}</a>)}
      </div>}
      {steps.map(step => <div key={step.index} className="e2e-step">
        <div className="e2e-step-head"><strong>{step.index}. {step.name}</strong> <code>{step.path}</code>
          <span className={cx('badge', resultTone(step.status))}>{resultLabel(step.status)}</span></div>
        {step.error && <div className="warn-box">{step.error}</div>}
        <table className="e2e-checks"><thead><tr><th>Check</th><th>Result</th><th>Expected</th><th>Actual</th><th>Source</th></tr></thead>
          <tbody>{step.checks.map((check, i) => <tr key={i}>
            <td>{check.label}</td><td><span className={cx('badge', resultTone(check.result))}>{resultLabel(check.result)}</span></td>
            <td>{showValue(check.expected)}{check.tolerance ? ` ±${check.tolerance}` : ''}</td><td>{showValue(check.actual)}</td>
            <td>{check.rule ? `Rule ${check.rule}: ${check.formula || ''}${check.source ? ` — ${check.source}` : ' — no source'}` : (step.expectation_source || '—')}</td>
          </tr>)}</tbody></table>
      </div>)}
      {run.log && <pre className="log-box" style={{ maxHeight: 280, overflow: 'auto' }}>{run.log}</pre>}
    </details>
  </div>
}

export function FlowReport({ report, projectId, onRunAgain, onOpenPlan, onHide, notify }: {
  report: RunReport
  projectId: string
  onRunAgain?: (planId: string) => void
  onOpenPlan?: (planId: string) => void
  onHide?: (runId: string, hidden: boolean) => void
  notify: (text: string, kind?: 'success' | 'error') => void
}) {
  const when = report.finished_at ? new Date(report.finished_at).toLocaleString() : ''
  const savesData = report.kind === 'suite' || Boolean(report.safety?.plan_saves_data)
  return <div className="flow-report">
    <div className="flow-report-top">
      <div>
        <small className="muted">{report.kind === 'suite' ? (report.trigger === 'schedule' ? 'SCHEDULED RUN' : 'MULTI-USER RUN') : 'FLOW RUN'} · {report.environment} · {when}</small>
        <h2>{report.kind === 'suite' ? `${report.plans_completed} of ${report.plans_requested} user flows` : report.plan_title}</h2>
        {(savesData && report.shared_record_name) || report.ended !== 'finished' ? <p className="muted">
          {savesData && report.shared_record_name ? `Test record ${report.shared_record_name}` : ''}
          {savesData && report.shared_record_name && report.ended !== 'finished' ? ' · ' : ''}
          {report.ended !== 'finished' ? `Run ${report.ended.replace('_', ' ')}` : ''}</p> : null}
      </div>
      {onHide && <button className="btn btn-ghost btn-sm" onClick={() => onHide(report.run_id, !report.hidden)}>
        {report.hidden ? 'Show in list again' : 'Hide this run'}</button>}
    </div>
    {report.runs ? report.runs.map(run => (
      <details key={run.index} open={run.result !== 'PASS'} className="flow-suite-run">
        <summary><strong>{run.index}. {run.plan_title}</strong> <span className={cx('badge', resultTone(run.result))}>{resultLabel(run.result)}</span></summary>
        <RunSection run={run} projectId={projectId} runId={report.run_id} title={run.plan_title || 'Flow'} environment={report.environment} showTitle={false} onOpenPlan={onOpenPlan} notify={notify} />
      </details>
    )) : <RunSection run={report} projectId={projectId} runId={report.run_id} title={report.plan_title || 'Flow'} environment={report.environment} showTitle={false} onOpenPlan={onOpenPlan} notify={notify}
      onRunAgain={onRunAgain && report.plan_id ? () => onRunAgain(report.plan_id!) : undefined} />}
  </div>
}
