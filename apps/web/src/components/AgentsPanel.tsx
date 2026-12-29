import { useCallback, useEffect, useMemo, useState } from 'react'
import { Activity, BadgeCheck, Bot, Bug, Check, Code2, Compass, Database, FileSearch, FileWarning, FlaskConical, Gauge, GitCompare, HelpCircle, ListChecks, Lock, Palette, Play, Plug, ScanSearch, ShieldCheck, Smartphone, Target, Users, X } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { API, request } from '../lib/api'
import type { ProjectSummary } from '../lib/types'
import { severityLabel } from '../lib/ui'

type AgentInfo = { key: string; name: string; agent_name: string; step: string; status?: 'ready' | 'planned'; does: string }
type GateReason = { code: string; path: string; message: string }
type AgentRunRow = { id: string; agent_name: string; outcome: string; items_inserted: number; items_rejected: number; created_at: string; gate_errors?: GateReason[] }
type AgentFindingRow = {
  id: string
  kind: string
  title: string
  detail: string
  source_ref: string
  quote: string
  approval_status: string
  payload: Record<string, unknown>
}

const kindLabels: Record<string, string> = {
  actor: 'Actor', dependency: 'Dependency', gap: 'Gap', question: 'Question', risk: 'Risk',
  automation: 'Script draft', live_qa: 'Live QA plan', exploratory: 'Exploratory finding', defect: 'Defect draft', review: 'Review', release: 'Release',
}

const stepNames: Record<string, string> = { Scenarios: 'Test design', 'Test cases': 'Run Tests', 'Run tests': 'Run Tests' }

const agentLooks: Record<string, { icon: LucideIcon; tone: string }> = {
  requirement: { icon: FileSearch, tone: 'blue' },
  'test-design': { icon: FlaskConical, tone: 'violet' },
  automation: { icon: Code2, tone: 'amber' },
  'live-qa': { icon: Play, tone: 'green' },
  explorer: { icon: Compass, tone: 'green' },
  defect: { icon: Bug, tone: 'red' },
  quality: { icon: Target, tone: 'green' },
  review: { icon: ShieldCheck, tone: 'cyan' },
  release: { icon: Gauge, tone: 'green' },
  'change-impact': { icon: GitCompare, tone: 'blue' },
  clarification: { icon: HelpCircle, tone: 'blue' },
  'role-matrix': { icon: Users, tone: 'violet' },
  'test-data': { icon: Database, tone: 'violet' },
  'test-quality': { icon: BadgeCheck, tone: 'violet' },
  'security-cases': { icon: Lock, tone: 'violet' },
  regression: { icon: ListChecks, tone: 'amber' },
  triage: { icon: Activity, tone: 'amber' },
  'api-test': { icon: Plug, tone: 'amber' },
  'db-check': { icon: Database, tone: 'amber' },
  appium: { icon: Smartphone, tone: 'amber' },
  prescan: { icon: ScanSearch, tone: 'cyan' },
  'scan-triage': { icon: FileWarning, tone: 'cyan' },
  'ui-design': { icon: Palette, tone: 'cyan' },
}

const outcomeLabels: Record<string, string> = { inserted: 'Done', rejected: 'Blocked by safety check', failed: 'Could not run' }

type Mutate = <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>

export function AgentsPanel({ projectId, summary, busy, mutate, defaultOpen = false }: { projectId: string; summary?: ProjectSummary | null; busy: boolean; mutate: Mutate; defaultOpen?: boolean }) {
  const [agents, setAgents] = useState<AgentInfo[]>([])
  const [runs, setRuns] = useState<AgentRunRow[]>([])
  const [findings, setFindings] = useState<AgentFindingRow[]>([])
  const [kind, setKind] = useState('all')
  const [showSuggestions, setShowSuggestions] = useState(false)
  const [openReasons, setOpenReasons] = useState<string | null>(null)
  const [openScript, setOpenScript] = useState<string | null>(null)
  const [showPlanned, setShowPlanned] = useState(false)
  const [showAgents, setShowAgents] = useState(defaultOpen)
  const [provider, setProvider] = useState<'local' | 'ollama'>('local')
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [scripts, setScripts] = useState<Record<string, string>>({})

  async function toggleScript(finding: AgentFindingRow) {
    if (openScript === finding.id) { setOpenScript(null); return }
    setOpenScript(finding.id)
    const fileName = String(finding.payload?.file_name || '')
    if (!scripts[finding.id] && fileName) {
      try {
        const text = await request<string>(`/projects/${projectId}/automation/drafts/${encodeURIComponent(fileName)}`)
        setScripts(current => ({ ...current, [finding.id]: text }))
      } catch (error) {
        setScripts(current => ({ ...current, [finding.id]: error instanceof Error ? error.message : 'Could not load the script.' }))
      }
    }
  }

  const load = useCallback(async () => {
    const [registry, runRows, findingRows] = await Promise.all([
      request<AgentInfo[]>('/agents'),
      request<AgentRunRow[]>(`/projects/${projectId}/agent-runs`),
      request<AgentFindingRow[]>(`/projects/${projectId}/agent-findings`),
    ])
    setAgents(registry)
    setRuns(runRows)
    setFindings(findingRows)
  }, [projectId])

  useEffect(() => { load().catch(() => undefined) }, [load])

  const lastRun = useMemo(() => {
    const map = new Map<string, AgentRunRow>()
    for (const run of runs) if (!map.has(run.agent_name)) map.set(run.agent_name, run)
    return map
  }, [runs])

  const pending = findings.filter(f => f.approval_status === 'pending')
  const kinds = Array.from(new Set(pending.map(f => f.kind)))
  const shown = pending.filter(f => kind === 'all' || f.kind === kind).slice(0, 50)

  function runBlockReason(agentKey: string): string | null {
    if (!summary) return null
    if (agentKey === 'test-design' || agentKey === 'quality' || agentKey === 'release') {
      return summary.requirements.approved === 0 ? 'Approve a requirement first' : null
    }
    if (agentKey === 'automation') {
      return summary.scenarios.approved === 0 ? 'Approve a test case first' : null
    }
    if (agentKey === 'defect') {
      return (summary.execution.failed + summary.execution.blocked) === 0 ? 'No failed or blocked runs yet' : null
    }
    if (agentKey === 'review') {
      return !summary.source_file && summary.requirements.total === 0 ? 'Upload a document first' : null
    }
    return null
  }

  function run(agent: AgentInfo) {
    if (agent.key === 'requirement') return
    void mutate(
      () => request(`/projects/${projectId}/agents/${agent.key}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider }) }),
      `${agent.name} finished (${provider === 'ollama' ? 'Ollama' : 'Local rules'})`,
      () => { void load() },
    )
  }

  function runAll() {
    void mutate(
      () => request(`/projects/${projectId}/agents/pipeline/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider }) }),
      `All agents finished (${provider === 'ollama' ? 'Ollama' : 'Local rules'}). Review what they suggested below.`,
      () => { void load() },
    )
  }

  function decide(finding: AgentFindingRow, status: 'approved' | 'rejected') {
    void mutate(
      () => request(`/projects/${projectId}/agent-findings/${finding.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ approval_status: status }) }),
      status === 'approved' ? 'Approved' : 'Rejected',
      () => {
        setFindings(current => current.map(item => item.id === finding.id ? { ...item, approval_status: status } : item))
        setSelectedIds(current => { if (!current.has(finding.id)) return current; const next = new Set(current); next.delete(finding.id); return next })
      },
    )
  }

  function decideBulk(ids: string[], status: 'approved' | 'rejected') {
    if (!ids.length) return
    const idSet = new Set(ids)
    void mutate(
      () => Promise.all(ids.map(id => request(`/projects/${projectId}/agent-findings/${id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ approval_status: status }) }))),
      `${ids.length} suggestions ${status}.`,
      () => {
        setFindings(current => current.map(item => idSet.has(item.id) ? { ...item, approval_status: status } : item))
        setSelectedIds(current => { const next = new Set(current); ids.forEach(id => next.delete(id)); return next })
      },
    )
  }

  const readyCount = agents.filter(agent => agent.status !== 'planned').length

  return <section className="home-card agents-panel">
    <div className="home-card-head">
      <div>
        <h3><Bot size={16} /> QA agents</h3>
        <p>{readyCount} ready, running on this computer. They only suggest: nothing is used until you approve it.</p>
      </div>
      <div className="agent-actions">
        <div className="segmented" role="group" aria-label="Agent engine">
          <button
            type="button"
            className={provider === 'local' ? 'active' : undefined}
            disabled={busy}
            title="Fast, rule-based checks on this PC"
            onClick={() => setProvider('local')}
          >Local rules</button>
          <button
            type="button"
            className={provider === 'ollama' ? 'active' : undefined}
            disabled={busy}
            title="Local AI on this PC (qwen2.5:1.5b) — slower, richer drafts"
            onClick={() => setProvider('ollama')}
          >Ollama (AI)</button>
        </div>
        <button type="button" className="secondary-btn" onClick={() => setShowAgents(open => !open)}>{showAgents ? 'Hide agents' : 'Show agents'}</button>
        <button className="home-btn" disabled={busy} title="Run test design, coverage, automation, defect, review and release agents in order." onClick={runAll}>
          <Play size={14} />{busy ? 'Running…' : 'Run all checks'}
        </button>
      </div>
    </div>
    {busy && <div className="quiet-note" role="status">
      {provider === 'ollama'
        ? 'Running with Ollama (local AI) on your PC… this can take 1–2 minutes per agent while the model thinks. Controls unlock when it finishes.'
        : 'Running local checks… controls unlock in a few seconds.'}
    </div>}

    {showAgents && <><ul className="agent-list">
      {agents.filter(agent => showPlanned || agent.status !== 'planned').map(agent => {
        const last = lastRun.get(agent.agent_name)
        const look = agentLooks[agent.key] || { icon: Bot, tone: 'idle' }
        const Icon = look.icon
        return <li key={agent.key} className={`agent-card tone-${look.tone}${agent.status === 'planned' ? ' is-planned' : ''}`}>
          <span className="agent-icon"><Icon size={17} /></span>
          <div className="agent-body">
            <b>{agent.name}</b> <small className="agent-step">{stepNames[agent.step] || agent.step}</small>
            <small>{agent.does}</small>
            {last && <small className={`agent-last outcome-${last.outcome}`}>
              Last run: {outcomeLabels[last.outcome] || last.outcome} · {last.items_inserted} suggested
            </small>}
            {last && (last.gate_errors?.length ?? 0) > 0 && <>
              <button type="button" className="agent-reasons-toggle" onClick={() => setOpenReasons(openReasons === last.id ? null : last.id)}>
                {openReasons === last.id ? 'Hide reasons' : `Show reasons (${last.gate_errors?.length})`}
              </button>
              {openReasons === last.id && <ul className="agent-reasons">
                {last.gate_errors?.slice(0, 20).map((reason, i) => <li key={`${reason.code}-${i}`}>
                  <b>{reason.code}</b> <span>{reason.path}</span>
                  <small>{reason.message}</small>
                </li>)}
              </ul>}
            </>}
          </div>
          {agent.status === 'planned'
            ? <span className="agent-soon">Coming soon</span>
            : agent.key === 'requirement'
              ? <small className="agent-hint">Runs from the Document tab</small>
              : agent.key === 'explorer'
              ? <small className="agent-hint">Runs from the Explore screen</small>
              : (() => {
                  const reason = runBlockReason(agent.key)
                  return <div className="agent-run-wrap">
                    <button className="home-btn" disabled={busy || Boolean(reason)} title={reason || `Run ${agent.name}`} onClick={() => run(agent)}><Play size={14} />Run</button>
                    {reason && <small className="agent-blocked">{reason}</small>}
                  </div>
                })()}
        </li>
      })}
    </ul>
    {agents.some(agent => agent.status === 'planned') && <button type="button" className="agent-reasons-toggle agent-planned-toggle" onClick={() => setShowPlanned(open => !open)}>
      {showPlanned ? 'Hide planned agents' : `Show ${agents.filter(agent => agent.status === 'planned').length} planned agents (not built yet)`}
    </button>}</>}

    <div className="home-card-head agent-findings-head">
      <div><h4>Suggestions to review</h4><p>{pending.length ? `${pending.length} pending review.` : 'Nothing pending review. Run an agent above; its suggestions appear here for you to approve or reject.'}</p></div>
      <div className="agent-actions">
        <a className="secondary-btn" href={`${API}/projects/${projectId}/module-report.docx`} target="_blank" rel="noreferrer" title="One Word report: Live QA results (Confirmed) and exploratory failures (Suggested)">Merged module report (Word)</a>
        {showSuggestions && kinds.length > 1 && <select value={kind} onChange={event => setKind(event.target.value)} aria-label="Filter suggestions">
          <option value="all">All types</option>
          {kinds.map(k => <option key={k} value={k}>{kindLabels[k] || k}</option>)}
        </select>}
        {pending.length > 0 && <button type="button" className="home-btn" onClick={() => setShowSuggestions(open => !open)}>
          {showSuggestions ? 'Collapse' : `Review (${pending.length})`}
        </button>}
      </div>
    </div>
    {showSuggestions && (shown.length ? <>
      <div className="editor-actions bulk-row">
        <label className="bulk-select-all">
          <input
            type="checkbox"
            checked={shown.every(f => selectedIds.has(f.id))}
            onChange={event => {
              setSelectedIds(current => {
                const next = new Set(current)
                shown.forEach(f => event.target.checked ? next.add(f.id) : next.delete(f.id))
                return next
              })
            }}
          />
          <span>Select shown ({shown.length})</span>
        </label>
        {selectedIds.size > 0 && <>
          <button type="button" className="approve-btn" disabled={busy} onClick={() => decideBulk([...selectedIds], 'approved')}><Check size={13} />Approve selected ({selectedIds.size})</button>
          <button type="button" className="reject-btn" disabled={busy} onClick={() => decideBulk([...selectedIds], 'rejected')}><X size={13} />Reject selected ({selectedIds.size})</button>
          <button type="button" className="quiet-btn" onClick={() => setSelectedIds(new Set())}>Clear</button>
        </>}
      </div>
      <ul className="agent-findings">
      {shown.map(finding => <li key={finding.id} className={selectedIds.has(finding.id) ? 'is-selected' : undefined}>
        <input
          type="checkbox"
          className="row-check"
          aria-label="Select suggestion"
          checked={selectedIds.has(finding.id)}
          onChange={() => setSelectedIds(current => { const next = new Set(current); next.has(finding.id) ? next.delete(finding.id) : next.add(finding.id); return next })}
        />
        <div>
          <span className="agent-kind">{kindLabels[finding.kind] || finding.kind}</span>
          {typeof finding.payload?.severity === 'string' && <span className={`agent-sev sev-${finding.payload.severity}`}>{severityLabel(String(finding.payload.severity))}</span>}
          <b>{finding.title}</b>
          {finding.detail && <small className="agent-detail">{finding.detail}</small>}
          <small className="agent-quote">From {finding.source_ref}: “{finding.quote}”</small>
          {finding.kind === 'exploratory' && typeof finding.payload?.run_id === 'string' && <small className="agent-links">
            {typeof finding.payload?.screenshot === 'string' && <><a href={`${API}/projects/${projectId}/explore/${finding.payload.run_id}/files/${finding.payload.screenshot}`} target="_blank" rel="noreferrer">Screenshot</a>{' · '}</>}
            <a href={`${API}/projects/${projectId}/explore/${finding.payload.run_id}/report.docx`} target="_blank" rel="noreferrer">Word report</a>{' · '}
            <a href={`${API}/projects/${projectId}/explore/${finding.payload.run_id}/report`} target="_blank" rel="noreferrer">Markdown report</a>
          </small>}
          {finding.kind === 'automation' && typeof finding.payload?.file_name === 'string' && <>
            <button type="button" className="agent-reasons-toggle" onClick={() => { void toggleScript(finding) }}>
              {openScript === finding.id ? 'Hide script' : 'View script'}
            </button>
            {openScript === finding.id && <pre className="agent-script">{scripts[finding.id] ?? 'Loading…'}</pre>}
          </>}
        </div>
        <div className="agent-actions">
          <button className="approve-btn" disabled={busy} onClick={() => decide(finding, 'approved')}><Check size={14} />Approve</button>
          <button className="reject-btn" disabled={busy} onClick={() => decide(finding, 'rejected')}><X size={14} />Reject</button>
        </div>
      </li>)}
    </ul></> : <div className="home-empty"><b>Nothing to review</b><small>Run an agent to get suggestions.</small></div>)}
  </section>
}
