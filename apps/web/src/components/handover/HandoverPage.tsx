import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Download } from 'lucide-react'
import { downloadFile, request } from '../../lib/api'
import type { Project } from '../../lib/types'
import { severityLabel } from '../../lib/ui'
import type { Screen } from '../Shell'

type Handover = {
  project: { id: string; name: string; description: string; testing_path: 'document' | 'existing_app'; source_file: string | null; created_at: string | null }
  how_to_run: {
    environments: Array<{ id: string; name: string; base_url: string | null; allowlisted: boolean; read_only: boolean; sandbox: boolean; saved_session: boolean; session_captured_at: string | null }>
    flows: Array<{ id: string; title: string; steps: number; writes_data: boolean; login_role: string | null; demo_account: string | null; last_result: string | null; last_run_at: string | null }>
    schedule: { enabled?: boolean; every_hours?: number; next_run_at?: string | null; last_result?: string | null } | null
  }
  coverage: {
    screens_known: number; explored_at: string | null; modules: string[]
    requirements: { approved?: number; total?: number; pending?: number }
    test_cases: { approved?: number; total?: number; pending?: number }
    flows_approved: number
  }
  last_results: {
    flows: { approved: number; passed: number; failed: number; not_verified: number; not_run: number; last_run_at: string | null }
    test_cases: { total?: number; passed?: number; failed?: number; blocked?: number; not_verified?: number; not_run?: number }
  }
  findings: {
    counts: Record<'open' | 'defect' | 'improvement' | 'question' | 'not_issue', number>
    explore_to_confirm: number
    defects: Array<{ title: string; severity: string; source: string | null; decided_at: string | null }>
    doc_questions: number; doc_gaps: number
  }
  evidence: {
    folder: string; flow_runs: number; executions: number
    recent_activity: Array<{ action: string; actor: string; created_at: string | null }>
  }
}

export function HandoverPage({ active, notify, onNavigate }: {
  active: Project | null
  notify: (text: string, kind?: 'success' | 'error') => void
  onNavigate: (screen: Screen) => void
}) {
  const [data, setData] = useState<Handover | null>(null)
  const [downloading, setDownloading] = useState(false)

  const load = useCallback(async () => {
    if (!active) return
    try { setData(await request<Handover>(`/projects/${active.id}/handover`)) }
    catch (error) { notify(error instanceof Error ? error.message : 'Could not load hand-over', 'error') }
  }, [active, notify])

  useEffect(() => { setData(null); void load() }, [load])

  if (!active) return <div className="empty-state panel"><h3>Choose a project first</h3><button className="primary-btn" onClick={() => onNavigate('start')}>Go to Dashboard</button></div>

  async function downloadWord() {
    if (!active) return
    setDownloading(true)
    try {
      await downloadFile(`/projects/${active.id}/handover/word`, `${active.name}-handover.docx`)
      notify('Project hand-over downloaded as Word.')
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Download failed', 'error')
    } finally { setDownloading(false) }
  }

  if (!data) return <div className="page-stack"><p className="muted">Loading hand-over…</p></div>

  const { project, how_to_run: run, coverage, last_results: res, findings, evidence } = data
  const ranCases = (res.test_cases.total || 0) - (res.test_cases.not_run || 0)

  return <div className="page-stack handover-page">
    <div className="page-heading">
      <div>
        <h2><BookOpen size={20} style={{ verticalAlign: 'text-bottom', marginRight: 8 }} />Project hand-over</h2>
        <p>Everything another tester needs to pick up {project.name}, on one page. No passwords or cookies are included.</p>
      </div>
      <div className="heading-actions">
        <button className="primary-btn" disabled={downloading} onClick={() => void downloadWord()}><Download size={14} />{downloading ? 'Preparing…' : 'Download Word'}</button>
      </div>
    </div>

    <section className="nb-card">
      <h3>About this project</h3>
      <table className="report-facts"><tbody>
        <tr><th>Name</th><td>{project.name}</td></tr>
        <tr><th>Description</th><td>{project.description || 'Not set'}</td></tr>
        <tr><th>Testing path</th><td>{project.testing_path === 'document' ? 'Document project (document → requirements → tests)' : 'Existing app (explore → end-to-end flows)'}</td></tr>
        <tr><th>Product document</th><td>{project.source_file || 'None uploaded'}</td></tr>
      </tbody></table>
    </section>

    <section className="nb-card">
      <div className="explore-run-head">
        <div><h3>How to run it</h3><small className="muted">Websites, sign-in setup and approved flows.</small></div>
        <button className="secondary-btn" onClick={() => onNavigate('setup')}>Open Settings</button>
      </div>
      {run.environments.length === 0 ? <p className="muted">No environments set up yet.</p> : <table className="report-facts">
        <thead><tr><th>Environment</th><th>Address</th><th>Allowlisted</th><th>May save QA-TEST</th><th>Saved sign-in</th></tr></thead>
        <tbody>{run.environments.map(env => <tr key={env.id}>
          <td><b>{env.name}</b></td>
          <td>{env.base_url || <span className="muted">Not set</span>}</td>
          <td>{env.allowlisted ? 'Yes' : 'No'}</td>
          <td>{env.sandbox ? 'Yes' : 'No'}</td>
          <td>{env.saved_session ? 'Saved' : 'None'}</td>
        </tr>)}</tbody>
      </table>}
      <h4>Approved end-to-end flows ({run.flows.length})</h4>
      {run.flows.length === 0 ? <p className="muted">No approved flows yet.</p> : <ul className="handover-list">
        {run.flows.map(flow => <li key={flow.id}>
          <b>{flow.title}</b> · {flow.steps} step(s) · {flow.writes_data ? 'saves QA-TEST data' : 'read-only'} · sign-in: {flow.login_role || flow.demo_account || 'saved browser sign-in or none'} · latest: {flow.last_result || 'not run'}
        </li>)}
      </ul>}
      {run.schedule?.enabled && <p className="muted">Scheduled re-run: every {run.schedule.every_hours} hour(s), last result: {run.schedule.last_result || 'none'}.</p>}
    </section>

    <div className="two-col">
      <section className="nb-card">
        <h3>What is covered</h3>
        <table className="report-facts"><tbody>
          <tr><th>Screens mapped by Explorer</th><td>{coverage.screens_known}{coverage.modules.length ? ` (${coverage.modules.join(', ')})` : ''}</td></tr>
          <tr><th>Last explored</th><td>{coverage.explored_at ? new Date(coverage.explored_at).toLocaleString() : 'Never'}</td></tr>
          <tr><th>Requirements approved</th><td>{coverage.requirements.approved ?? 0} of {coverage.requirements.total ?? 0}</td></tr>
          <tr><th>Test cases approved</th><td>{coverage.test_cases.approved ?? 0} of {coverage.test_cases.total ?? 0}</td></tr>
          <tr><th>Approved flows</th><td>{coverage.flows_approved}</td></tr>
        </tbody></table>
      </section>

      <section className="nb-card">
        <h3>Last results</h3>
        <table className="report-facts"><tbody>
          <tr><th>Flows passed</th><td>{res.flows.passed} of {res.flows.approved} ({res.flows.failed} failed, {res.flows.not_verified} not verified, {res.flows.not_run} not run)</td></tr>
          <tr><th>Latest flow run</th><td>{res.flows.last_run_at ? new Date(res.flows.last_run_at).toLocaleString() : 'Never'}</td></tr>
          <tr><th>Test cases run</th><td>{ranCases} of {res.test_cases.total ?? 0} ({res.test_cases.passed ?? 0} passed, {(res.test_cases.failed ?? 0) + (res.test_cases.blocked ?? 0)} failed/blocked)</td></tr>
        </tbody></table>
      </section>
    </div>

    <section className="nb-card">
      <div className="explore-run-head">
        <div><h3>Open findings</h3><small className="muted">Decided findings feed the reports; open ones still wait for a person.</small></div>
        <button className="secondary-btn" onClick={() => onNavigate('findings')}>Open Findings</button>
      </div>
      <table className="report-facts"><tbody>
        <tr><th>Waiting to be decided</th><td>{findings.counts.open}</td></tr>
        <tr><th>Explorer findings to confirm</th><td>{findings.explore_to_confirm}</td></tr>
        <tr><th>Decided defects</th><td>{findings.counts.defect}</td></tr>
        <tr><th>Decided improvements</th><td>{findings.counts.improvement}</td></tr>
        <tr><th>Decided questions</th><td>{findings.counts.question}</td></tr>
        <tr><th>Open document questions and gaps</th><td>{findings.doc_questions} question(s), {findings.doc_gaps} gap(s)</td></tr>
      </tbody></table>
      {findings.defects.length > 0 && <>
        <h4>Decided defects</h4>
        <ul className="handover-list">{findings.defects.map((item, i) => <li key={i}>
          <span className={`agent-sev sev-${item.severity}`}>{severityLabel(item.severity)}</span> {item.title}
        </li>)}</ul>
      </>}
    </section>

    <section className="nb-card">
      <div className="explore-run-head">
        <div><h3>Where evidence is</h3><small className="muted">Screenshots, logs and reports stay on this computer.</small></div>
        <button className="secondary-btn" onClick={() => onNavigate('evidence')}>Open History</button>
      </div>
      <table className="report-facts"><tbody>
        <tr><th>Project folder</th><td><code>{evidence.folder}</code></td></tr>
        <tr><th>Recorded flow runs</th><td>{evidence.flow_runs}</td></tr>
        <tr><th>Recorded test case executions</th><td>{evidence.executions}</td></tr>
      </tbody></table>
    </section>
  </div>
}
