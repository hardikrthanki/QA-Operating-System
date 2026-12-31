import { useCallback, useEffect, useState } from 'react'
import { Dashboard } from './components/Dashboard'
import { EndToEndFlows } from './components/EndToEndFlows'
import { ExplorePage } from './components/explore/ExplorePage'
import { FindingsPage } from './components/findings/FindingsPage'
import { Overview } from './components/Overview'
import { Requirements } from './components/Requirements'
import { Setup } from './components/Setup'
import { NEW_PROJECT, Shell, type Screen } from './components/Shell'
import { TestCases } from './components/TestCases'
import { UatPage } from './components/uat/UatPage'
import { UatTestingPage } from './components/uattest/UatTestingPage'
import { Vision } from './components/Vision'
import { Workflow } from './components/Workflow'
import { request } from './lib/api'
import { AgentsPage, EvidencePage, PlannedPage, ReleasePage, ReportsPage, RieTabs } from './components/Pages'
import type { Health, Project, ProjectSummary, QaRunResult } from './lib/types'

export default function App() {
  const [screen, setScreen] = useState<Screen>('start')
  const [projects, setProjects] = useState<Project[]>([])
  const [activeId, setActiveId] = useState('')
  const [health, setHealth] = useState<Health | null>(null)
  const [healthChecked, setHealthChecked] = useState(false)
  const [healthError, setHealthError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ text: string; kind: 'success' | 'error' } | null>(null)
  const [mobileMenu, setMobileMenu] = useState(false)
  const [projectsReady, setProjectsReady] = useState(false)
  const [summary, setSummary] = useState<ProjectSummary | null>(null)
  const [dataVersion, setDataVersion] = useState(0)
  const [creating, setCreating] = useState(false)
  const [suggestions, setSuggestions] = useState(0)
  const [loadError, setLoadError] = useState('')
  const [retrying, setRetrying] = useState(false)
  const active = projects.find(project => project.id === activeId) || null

  const notify = useCallback((text: string, kind: 'success' | 'error' = 'success') => {
    setNotice({ text, kind })
    window.setTimeout(() => setNotice(null), 4500)
  }, [])

  const refreshProjects = useCallback(async (keepId?: string) => {
    const data = await request<Project[]>('/projects')
    setProjects(data)
    const preferred = keepId || activeId
    const fallback = data.find(project => project.status !== 'Archived') || data[0]
    setActiveId(data.some(project => project.id === preferred) ? preferred : fallback?.id || '')
    setProjectsReady(true)
  }, [activeId])

  const refreshHealth = useCallback(async () => {
    try { setHealth(await request<Health>('/health')); setHealthError('') }
    catch (error) { setHealth(null); setHealthError(error instanceof Error ? error.message : 'Backend unavailable') }
    finally { setHealthChecked(true) }
  }, [])

  // On failure keep the last numbers that did load and say so, rather than showing zeros that look like an empty project.
  const refreshSummary = useCallback(async () => {
    if (!activeId) { setSummary(null); setSuggestions(0); setLoadError(''); return }
    const failed: string[] = []
    try { setSummary(await request<ProjectSummary>(`/projects/${activeId}/summary`)) }
    catch (error) { failed.push(`project summary (${error instanceof Error ? error.message : 'no response'})`) }
    try { setSuggestions((await request<{ approval_status: string }[]>(`/projects/${activeId}/agent-findings`)).filter(item => item.approval_status === 'pending').length) }
    catch (error) { failed.push(`agent suggestions (${error instanceof Error ? error.message : 'no response'})`) }
    setLoadError(failed.join('; '))
  }, [activeId])

  useEffect(() => {
    refreshProjects().catch(error => setHealthError(error instanceof Error ? error.message : 'Cannot reach the API'))
    refreshHealth()
    const interval = window.setInterval(refreshHealth, 7000)
    return () => window.clearInterval(interval)
  }, [refreshHealth, refreshProjects])
  useEffect(() => { setSummary(null); refreshSummary() }, [refreshSummary])
  useEffect(() => { window.scrollTo(0, 0) }, [screen])

  async function mutate<T>(work: () => Promise<T>, message: string, after?: (result: T) => void) {
    setBusy(true)
    try { const result = await work(); await after?.(result); await Promise.all([refreshHealth(), refreshSummary()]); notify(message) }
    catch (error) { notify(error instanceof Error ? error.message : 'Something went wrong', 'error') }
    finally { setBusy(false) }
  }

  function runQa() {
    if (!active) return
    void mutate(
      () => request<QaRunResult>(`/projects/${active.id}/qa/run`, { method: 'POST' }),
      'QA run finished. New draft test cases are waiting for your review on Test design. Nothing was approved for you.',
      () => { setDataVersion(version => version + 1) },
    )
  }

  function selectProject(id: string) {
    if (id === NEW_PROJECT) { setCreating(true); setScreen('start'); return }
    setCreating(false)
    setActiveId(id)
  }

  const flow = { summary, busy, onRunQa: runQa, dataVersion }
  const rie = screen === 'review' || screen === 'requirements' || screen === 'scenarios'

  return <Shell
    screen={screen}
    setScreen={setScreen}
    projects={projects}
    active={active}
    summary={active ? summary : null}
    suggestions={suggestions}
    health={health}
    healthChecked={healthChecked}
    mobileMenu={mobileMenu}
    setMobileMenu={setMobileMenu}
    notice={notice}
    setNotice={setNotice}
  >
    {active && loadError && <div className="load-error" role="alert">
      <div>
        <b>Couldn't load project data</b>
        <span>PIOS could not read the {loadError}. {summary ? 'The numbers shown are from the last successful load and may be out of date.' : 'Counts are missing, not zero.'}</span>
      </div>
      <button type="button" className="secondary-btn" disabled={retrying} onClick={() => { setRetrying(true); void refreshSummary().finally(() => setRetrying(false)) }}>{retrying ? 'Retrying…' : 'Retry'}</button>
    </div>}
    {screen === 'dashboard' && <Dashboard activeId={activeId} onOpenProject={id => { setActiveId(id); setScreen('start') }} />}
    {screen === 'start' && <Overview active={active} projects={projects} projectsReady={projectsReady} creating={creating} setCreating={setCreating} onSelectProject={selectProject} suggestions={suggestions} mutate={mutate} refreshProjects={refreshProjects} onNavigate={setScreen} {...flow} />}
    {screen === 'setup' && <Setup active={active} health={health} healthError={healthError} notify={notify} mutate={mutate} refreshProjects={refreshProjects} onNavigate={setScreen} {...flow} />}
    {rie && active && <RieTabs screen={screen} summary={summary} onNavigate={setScreen} />}
    {screen === 'review' && <Requirements active={active} notify={notify} mutate={mutate} section="review" onNavigate={setScreen} {...flow} />}
    {screen === 'requirements' && <Requirements active={active} notify={notify} mutate={mutate} section="requirements" onNavigate={setScreen} {...flow} />}
    {screen === 'scenarios' && <Requirements active={active} notify={notify} mutate={mutate} section="scenarios" onNavigate={setScreen} {...flow} />}
    {screen === 'cases' && <TestCases active={active} notify={notify} mutate={mutate} onNavigate={setScreen} {...flow} />}
    {screen === 'flows' && active && <EndToEndFlows project={active} notify={notify} onOpenSetup={() => setScreen('setup')} />}
    {screen === 'flows' && !active && <div className="card"><p className="muted">Select or create a project first to build End-to-End Flows.</p></div>}
    {screen === 'release' && <ReleasePage active={active} summary={summary} dataVersion={dataVersion} onNavigate={setScreen} />}
    {screen === 'observability' && <PlannedPage code="OI" title="Monitoring" onNavigate={setScreen} />}
    {screen === 'knowledge' && <PlannedPage code="RAG" title="Knowledge" onNavigate={setScreen} />}
    {screen === 'explore' && <ExplorePage active={active} busy={busy} mutate={mutate} notify={notify} onNavigate={setScreen} />}
    {screen === 'uattest' && <UatTestingPage key={activeId} active={active} notify={notify} onNavigate={setScreen} />}
    {screen === 'uat' && <UatPage key={activeId} active={active} notify={notify} onNavigate={setScreen} />}
    {screen === 'findings' && <FindingsPage active={active} notify={notify} onNavigate={setScreen} />}
    {screen === 'agents' && <AgentsPage active={active} summary={summary} busy={busy} mutate={mutate} onNavigate={setScreen} />}
    {screen === 'evidence' && <EvidencePage active={active} dataVersion={dataVersion} onNavigate={setScreen} />}
    {screen === 'reports' && <ReportsPage active={active} notify={notify} onNavigate={setScreen} />}
    {screen === 'workflow' && <Workflow active={active} summary={summary} onNavigate={setScreen} />}
    {screen === 'vision' && <Vision />}
  </Shell>
}
