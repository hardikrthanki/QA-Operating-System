import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  Activity, Archive, ArrowDownToLine, ArrowUpRight, Bot, Check, ChevronDown, CircleHelp,
  ClipboardCheck, Cloud, Code2, Database, FileText, FolderGit2, Gauge, KeyRound, LayoutDashboard,
  LockKeyhole, Menu, Plus, RefreshCw, Settings2, ShieldCheck, Sparkles,
  Upload, X, XCircle,
} from 'lucide-react'
import type { Audit, CredentialStatus, Environment, Execution, Health, Project, ProjectProfile, Requirement, Source, TestCase } from './lib/types'

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'
type Screen = 'overview' | 'testing'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, init)
  const contentType = response.headers.get('content-type') || ''
  const data = contentType.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) throw new Error(typeof data === 'object' && data?.detail ? data.detail : `Request failed (${response.status})`)
  return data as T
}

function cx(...values: Array<string | false | undefined>) { return values.filter(Boolean).join(' ') }
function time(value: string) { return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) }
const profileDefaults = (): ProjectProfile => ({
  repository_provider: 'Local', application_type: 'Web', automation_framework: '',
  api_testing: { enabled: false, framework: '', base_url: '', collection_path: '', auth_type: 'None' },
  database_type: 'SQLite', environment_names: ['Local', 'Dev', 'QA', 'UAT', 'Staging', 'Prod'],
  capabilities: { requirements: true, source_analysis: false, api_testing: false, web_testing: true, mobile_testing: false, database_validation: false, evidence_reporting: true },
})
function hydrateProfile(value?: Partial<ProjectProfile> | null): ProjectProfile {
  const defaults = profileDefaults()
  return { ...defaults, ...value, api_testing: { ...defaults.api_testing, ...value?.api_testing }, capabilities: { ...defaults.capabilities, ...value?.capabilities }, environment_names: value?.environment_names || defaults.environment_names }
}

export default function App() {
  const [screen, setScreen] = useState<Screen>('overview')
  const [projects, setProjects] = useState<Project[]>([])
  const [activeId, setActiveId] = useState('')
  const [health, setHealth] = useState<Health | null>(null)
  const [healthError, setHealthError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ text: string; kind: 'success' | 'error' } | null>(null)
  const [mobileMenu, setMobileMenu] = useState(false)
  const active = projects.find(project => project.id === activeId) || null

  const notify = useCallback((text: string, kind: 'success' | 'error' = 'success') => {
    setNotice({ text, kind })
    window.setTimeout(() => setNotice(null), 4500)
  }, [])

  const refreshProjects = useCallback(async (keepId?: string) => {
    const data = await request<Project[]>('/projects')
    setProjects(data)
    const preferred = keepId || activeId
    setActiveId(data.some(project => project.id === preferred) ? preferred : data[0]?.id || '')
  }, [activeId])

  const refreshHealth = useCallback(async () => {
    try { setHealth(await request<Health>('/health')); setHealthError('') }
    catch (error) { setHealth(null); setHealthError(error instanceof Error ? error.message : 'Backend unavailable') }
  }, [])

  useEffect(() => {
    refreshProjects().catch(error => setHealthError(error instanceof Error ? error.message : 'Cannot reach the API'))
    refreshHealth()
    const interval = window.setInterval(refreshHealth, 7000)
    return () => window.clearInterval(interval)
  }, [refreshHealth, refreshProjects])

  async function mutate<T>(work: () => Promise<T>, message: string, after?: (result: T) => void) {
    setBusy(true)
    try { const result = await work(); after?.(result); await refreshHealth(); notify(message) }
    catch (error) { notify(error instanceof Error ? error.message : 'Something went wrong', 'error') }
    finally { setBusy(false) }
  }

  return <div className="app-shell">
    <aside className={cx('sidebar', mobileMenu && 'sidebar-open')}>
      <div className="brand"><div className="brand-mark"><Activity size={19} /></div><span>AI QA <b>Platform</b></span><button className="icon-btn mobile-close" aria-label="Close navigation" onClick={() => setMobileMenu(false)}><X size={18} /></button></div>
      <div className="workspace-chip"><div className="workspace-avatar">QA</div><div><b>Personal workspace</b><small>Local instance</small></div><ChevronDown size={15} /></div>
      <div className="nav-label">WORKSPACE</div>
      <nav className="side-nav" aria-label="Main navigation">
        <button className={cx('nav-item', screen === 'overview' && 'active')} onClick={() => { setScreen('overview'); setMobileMenu(false) }}><LayoutDashboard size={17} />Overview</button>
        <button className={cx('nav-item', screen === 'testing' && 'active')} onClick={() => { setScreen('testing'); setMobileMenu(false) }}><ClipboardCheck size={17} />Requirements &amp; Testing</button>
      </nav>
      <div className="nav-label roadmap-label">PLATFORM ROADMAP</div>
      <div className="roadmap-list">
        <Roadmap icon={<Sparkles size={15} />} name="AI analysis" />
        <Roadmap icon={<Code2 size={15} />} name="Source impact" />
        <Roadmap icon={<Cloud size={15} />} name="API & integrations" />
        <Roadmap icon={<Database size={15} />} name="Cross-layer checks" />
        <Roadmap icon={<ArrowDownToLine size={15} />} name="Evidence reports" />
      </div>
      <div className="sidebar-bottom"><div className="local-note"><LockKeyhole size={15} /><span>Data stays on this device</span></div><div className="profile-mini"><div className="profile-avatar">H</div><div><b>Local user</b><small>Personal plan</small></div><Settings2 size={15} /></div></div>
    </aside>
    {mobileMenu && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileMenu(false)} />}
    <main className="main-area">
      <header className="topbar">
        <div className="topbar-title"><button className="icon-btn menu-trigger" aria-label="Open navigation" onClick={() => setMobileMenu(true)}><Menu size={20} /></button><div><span className="eyebrow">PERSONAL QA WORKSPACE</span><h1>{screen === 'overview' ? 'Overview' : 'Requirements & Testing'}</h1></div></div>
        <div className="topbar-actions"><div className="top-project"><span className="status-dot" /><span>{active?.name || 'No active project'}</span><ChevronDown size={14} /></div><button className="icon-btn" title="Refresh status" onClick={() => { refreshHealth(); refreshProjects() }}><RefreshCw size={16} /></button><div className={cx('health-pill', health ? 'online' : 'offline')}><span className="pulse-dot" />{health ? 'System healthy' : 'API offline'}</div><div className="top-avatar">H</div></div>
      </header>
      {active && <div className="context-strip"><span><FolderGit2 size={14} />{active.git_branch || (active.repo_path ? 'Branch unavailable' : 'Repository not linked')}{active.git_commit && <code>{active.git_commit.slice(0, 7)}</code>}</span><span className="context-divider" /><span><Activity size={14} />{active.environments.find(env => env.is_allowlisted)?.name || 'No environment allowlisted'}</span><span className="context-spacer" /><span className="local-path"><LockKeyhole size={13} /> Local only</span></div>}
      <section className="page-content">
        {screen === 'overview' ? <Overview active={active} projects={projects} busy={busy} health={health} healthError={healthError} notify={notify} mutate={mutate} refreshProjects={refreshProjects} onSelect={setActiveId} /> : <Testing active={active} notify={notify} mutate={mutate} />}
      </section>
    </main>
    {notice && <div className={cx('toast', notice.kind)} role="status">{notice.kind === 'success' ? <Check size={17} /> : <XCircle size={17} />}{notice.text}<button className="toast-close" aria-label="Dismiss" onClick={() => setNotice(null)}><X size={15} /></button></div>}
  </div>
}

function Roadmap({ icon, name }: { icon: ReactNode; name: string }) { return <div className="roadmap-item"><span>{icon}</span><span>{name}</span><i>Later</i></div> }

function Overview({ active, projects, busy, health, healthError, notify, mutate, refreshProjects, onSelect }: {
  active: Project | null; projects: Project[]; busy: boolean; health: Health | null; healthError: string;
  notify: (text: string, kind?: 'success' | 'error') => void; mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>;
  refreshProjects: (keepId?: string) => Promise<void>; onSelect: (id: string) => void
}) {
  const [showCreate, setShowCreate] = useState(!active)
  const [name, setName] = useState(''); const [description, setDescription] = useState(''); const [repoPath, setRepoPath] = useState('')
  const [createProfile, setCreateProfile] = useState<ProjectProfile>(profileDefaults)
  const [editing, setEditing] = useState(false)
  const [editName, setEditName] = useState(''); const [editDescription, setEditDescription] = useState(''); const [editRepo, setEditRepo] = useState('')
  const [editProfile, setEditProfile] = useState<ProjectProfile>(profileDefaults)
  const [reconnectRepo, setReconnectRepo] = useState(''); const [reconnectStorage, setReconnectStorage] = useState('')
  const [audit, setAudit] = useState<Audit[]>([]); const [credential, setCredential] = useState<CredentialStatus | null>(null)
  const [credentialName, setCredentialName] = useState(''); const [username, setUsername] = useState(''); const [secret, setSecret] = useState('')
  const [envDrafts, setEnvDrafts] = useState<Record<string, { url: string; allow: boolean }>>({})

  const loadProjectData = useCallback(async () => {
    if (!active) { setAudit([]); setCredential(null); return }
    const [events, status] = await Promise.all([
      request<Audit[]>(`/projects/${active.id}/audit`),
      request<CredentialStatus>(`/projects/${active.id}/credentials`),
    ])
    setAudit(events); setCredential(status)
    setEnvDrafts(Object.fromEntries(active.environments.map(env => [env.id, { url: env.base_url || '', allow: env.is_allowlisted }])))
  }, [active])

  useEffect(() => { loadProjectData().catch(() => {}) }, [loadProjectData])
  useEffect(() => { if (active && !editing) { setEditName(active.name); setEditDescription(active.description); setEditRepo(active.repo_path || ''); setEditProfile(hydrateProfile(active.profile)) } }, [active, editing])

  async function createProject(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    await mutate(() => request<Project>('/projects', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, description, repo_path: repoPath || null, profile: createProfile }) }), 'Project created. Your data is saved locally.', async project => { await refreshProjects(project.id); setShowCreate(false); setName(''); setDescription(''); setRepoPath(''); setCreateProfile(profileDefaults()) })
  }
  async function updateProject(event: FormEvent) {
    event.preventDefault(); if (!active) return
    await mutate(() => request<Project>(`/projects/${active.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: editName, description: editDescription, repo_path: editRepo || null, profile: editProfile }) }), 'Project profile updated.', async project => { await refreshProjects(project.id); setEditing(false) })
  }
  async function reconnect(event: FormEvent) {
    event.preventDefault(); if (!active || (!reconnectRepo && !reconnectStorage)) return
    await mutate(() => request<{ files_recovered: number }>(`/projects/${active.id}/reconnect`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ repo_path: reconnectRepo || null, local_storage_path: reconnectStorage || null }) }), 'Project paths reconnected.', async result => { await refreshProjects(active.id); setReconnectRepo(''); setReconnectStorage(''); notify(`Reconnected. ${result.files_recovered} file(s) recovered without overwriting existing files.`) })
  }
  async function saveEnvironment(env: Environment) {
    if (!active) return
    const draft = envDrafts[env.id]; if (!draft) return
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ base_url: draft.url || null, is_allowlisted: env.is_read_only ? false : draft.allow }) }), `${env.name} settings saved.`, () => refreshProjects(active.id))
  }
  async function saveCredential(event: FormEvent) {
    event.preventDefault(); if (!active) return
    await mutate(() => request(`/projects/${active.id}/credentials`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ credential_name: credentialName, username, secret }) }), 'Credential saved securely.', async () => { setSecret(''); setUsername(''); setCredentialName(''); await loadProjectData() })
  }
  async function archiveProject() {
    if (!active || !window.confirm(`Archive ${active.name}? It will remain stored on this device.`)) return
    await mutate(() => request<Project>(`/projects/${active.id}/archive`, { method: 'POST' }), 'Project archived.', async () => { await refreshProjects(''); setEditing(false) })
  }

  return <>
    <div className="page-heading"><div><div className="eyebrow">YOUR QA COMMAND CENTER</div><h2>Welcome to your workspace<span className="heading-period">.</span></h2><p>Connect a project, shape your test strategy, and keep quality work in one place.</p></div><div className="heading-project-select"><label htmlFor="project-switch">ACTIVE PROJECT</label><div className="select-wrap"><FolderGit2 size={16} /><select id="project-switch" value={active?.id || ''} onChange={event => onSelect(event.target.value)}><option value="">Choose a project</option>{projects.map(project => <option key={project.id} value={project.id}>{project.name}{project.status === 'Archived' ? ' · Archived' : ''}</option>)}</select><ChevronDown size={14} /></div></div></div>

    <div className="metric-grid">
      <Metric icon={<FolderGit2 />} label="Projects" value={String(projects.filter(project => project.status !== 'Archived').length).padStart(2, '0')} sub="In your workspace" tone="blue" />
      <Metric icon={<ClipboardCheck />} label="Requirements" value={active ? '—' : '0'} sub={active ? 'Open the testing workspace' : 'Add a project to begin'} tone="violet" />
      <Metric icon={<ShieldCheck />} label="Environments" value={String(active?.environments.filter(env => env.is_allowlisted).length || 0).padStart(2, '0')} sub="Explicitly allowlisted" tone="green" />
      <Metric icon={<Activity />} label="System status" value={health ? 'Online' : 'Offline'} sub={health ? `API v${health.version}` : healthError || 'Waiting for backend'} tone={health ? 'green' : 'red'} />
    </div>

    {!active || showCreate ? <section className="panel create-panel"><div className="panel-heading"><div className="section-icon blue"><Plus size={18} /></div><div><h3>{active ? 'Add another project' : 'Create your first project'}</h3><p>Project data and evidence stay inside your local runtime folder.</p></div>{active && <button className="icon-btn push-right" aria-label="Close form" onClick={() => setShowCreate(false)}><X size={17} /></button>}</div><form className="form-grid" onSubmit={createProject}><label>Project name <input required maxLength={200} value={name} onChange={event => setName(event.target.value)} placeholder="e.g. OOLTool" /></label><label>Repository path <input value={repoPath} onChange={event => setRepoPath(event.target.value)} placeholder="Optional local folder path" /></label><label className="span-two">Description <textarea rows={2} value={description} onChange={event => setDescription(event.target.value)} placeholder="What does this project do?" /></label><div className="span-two"><ProfileFields value={createProfile} onChange={setCreateProfile} /></div><div className="form-actions span-two"><span className="form-hint"><LockKeyhole size={14} />Secrets never belong in project profiles.</span><button className="primary-btn" disabled={busy || !name.trim()}><Plus size={16} />Create project</button></div></form></section> : <>
      <div className="overview-grid">
        <section className="panel project-panel"><div className="panel-heading"><div className="section-icon blue"><FolderGit2 size={17} /></div><div><h3>Project profile</h3><p>Identity and repository details</p></div><div className="panel-actions push-right"><span className={cx('status-badge', active.status === 'Archived' ? 'neutral' : 'success')}>{active.status}</span><button className="text-button" onClick={() => setEditing(!editing)}>{editing ? 'Cancel' : 'Edit details'}</button></div></div>
          {editing ? <form className="form-grid compact" onSubmit={updateProject}><label>Project name<input required value={editName} onChange={event => setEditName(event.target.value)} /></label><label>Repository path<input value={editRepo} onChange={event => setEditRepo(event.target.value)} placeholder="Optional folder path" /></label><label className="span-two">Description<textarea rows={2} value={editDescription} onChange={event => setEditDescription(event.target.value)} /></label><div className="span-two"><ProfileFields value={editProfile} onChange={setEditProfile} /></div><div className="form-actions span-two"><button className="primary-btn" disabled={busy}><Check size={15} />Save changes</button></div></form> : <div className="profile-details"><div className="profile-title-row"><div className="project-large-icon">{active.name.slice(0, 1).toUpperCase()}</div><div><h4>{active.name}</h4><p>{active.description || 'No description added yet.'}</p></div></div><div className="detail-columns"><Detail label="Repository provider" value={active.profile.repository_provider} icon={<FolderGit2 size={14} />} /><Detail label="Application type" value={active.profile.application_type} icon={<Code2 size={14} />} /><Detail label="Automation framework" value={active.profile.automation_framework || 'Not selected'} icon={<ClipboardCheck size={14} />} /><Detail label="API testing" value={active.profile.api_testing.enabled ? `${active.profile.api_testing.framework || 'Configured'} · enabled` : 'Disabled'} icon={<Cloud size={14} />} /><Detail label="Database" value={active.profile.database_type || 'Not selected'} icon={<Database size={14} />} /><Detail label="Environment labels" value={active.profile.environment_names.join(', ')} icon={<Activity size={14} />} /><Detail label="Branch" value={active.git_branch || '—'} icon={<GitBranchIcon />} /><Detail label="Commit" value={active.git_commit ? active.git_commit.slice(0, 10) : '—'} icon={<Code2 size={14} />} /></div></div>}
          <div className="panel-footer"><span><LockKeyhole size={14} />{active.local_storage_path}</span><button className="danger-link" onClick={archiveProject} disabled={active.status === 'Archived'}><Archive size={14} />Archive project</button></div>
        </section>
        <section className="panel health-panel"><div className="panel-heading"><div className="section-icon green"><Gauge size={17} /></div><div><h3>System health</h3><p>Live local service checks</p></div><span className={cx('health-tag push-right', health ? 'online' : 'offline')}><span className="pulse-dot" />{health ? 'Operational' : 'Unavailable'}</span></div><div className="health-list"><HealthRow name="FastAPI backend" detail={health ? `Version ${health.version}` : healthError || 'Could not connect'} good={!!health} /><HealthRow name="Database" detail={health ? 'SQLite · local file' : 'Waiting for API'} good={!!health && health.database === 'ok'} /><HealthRow name="Runtime storage" detail={health?.runtime_root || 'Unavailable'} good={!!health} /><HealthRow name="Credential store" detail={credential?.available ? credential.backend : credential?.message || 'Checking OS keyring'} good={!!credential?.available} /></div><div className="health-foot"><span>Health is checked every 7 seconds</span><button className="icon-btn" onClick={() => window.location.reload()} title="Reload dashboard"><RefreshCw size={15} /></button></div></section>
      </div>

      <div className="section-heading"><div><div className="eyebrow">SAFETY &amp; CONFIGURATION</div><h3>Environment access</h3><p>Only run approved tests against environments you explicitly allowlist.</p></div><span className="read-only-note"><LockKeyhole size={14} />Production is always blocked</span></div>
      <section className="panel env-panel"><div className="env-table-head"><span>ENVIRONMENT</span><span>BASE URL</span><span>ACCESS</span><span>SAFETY</span><span /></div>{active.environments.map(env => <div className="env-row" key={env.id}><div className="env-name"><span className={cx('env-dot', env.is_read_only ? 'gray' : env.is_allowlisted ? 'green' : 'blue')} /><b>{env.name}</b></div><input aria-label={`${env.name} base URL`} className="env-url" value={envDrafts[env.id]?.url || ''} onChange={event => setEnvDrafts(current => ({ ...current, [env.id]: { url: event.target.value, allow: current[env.id]?.allow || false } }))} placeholder="https://qa.example.local" disabled={env.is_read_only} /><label className="switch-label"><input type="checkbox" checked={envDrafts[env.id]?.allow || false} disabled={env.is_read_only || !envDrafts[env.id]?.url} onChange={event => setEnvDrafts(current => ({ ...current, [env.id]: { ...current[env.id], allow: event.target.checked } }))} /><span className="switch" /><span>{envDrafts[env.id]?.allow ? 'Allowlisted' : 'Blocked'}</span></label><span className={cx('status-badge', env.is_read_only ? 'danger' : env.is_allowlisted ? 'success' : 'neutral')}>{env.is_read_only ? 'Read only' : env.is_allowlisted ? 'Ready to test' : 'Not approved'}</span><button className="save-small" onClick={() => saveEnvironment(env)} disabled={busy || env.is_read_only}>Save</button></div>)}<div className="env-explainer"><ShieldCheck size={15} />A URL is never tested until you save it as allowlisted. Production remains read-only.</div></section>

      <div className="lower-grid"><section className="panel credential-panel"><div className="panel-heading"><div className="section-icon violet"><KeyRound size={17} /></div><div><h3>Credential Manager</h3><p>Secrets are stored in Windows Credential Manager.</p></div><span className={cx('status-badge', credential?.available ? 'success' : 'warning', 'push-right')}>{credential?.available ? 'Secure storage ready' : 'Unavailable'}</span></div>{credential?.credential_names.length ? <div className="credential-list">{credential.credential_names.map(item => <span className="credential-chip" key={item}><KeyRound size={13} />{item}<i>Stored securely</i></span>)}</div> : <div className="empty-inline"><LockKeyhole size={16} />No project credentials saved.</div>}<form className="credential-form" onSubmit={saveCredential}><input required aria-label="Credential name" placeholder="Credential label" value={credentialName} onChange={event => setCredentialName(event.target.value)} /><input required aria-label="Username" placeholder="Username" value={username} onChange={event => setUsername(event.target.value)} /><input required type="password" autoComplete="new-password" aria-label="Secret" placeholder="Password or token" value={secret} onChange={event => setSecret(event.target.value)} /><button className="secondary-btn" disabled={busy || !credential?.available}><Plus size={15} />Save secret</button></form><p className="tiny-copy"><ShieldCheck size={13} />Secret values never appear in this dashboard or SQLite.</p></section>
        <section className="panel audit-panel"><div className="panel-heading"><div className="section-icon orange"><Activity size={17} /></div><div><h3>Recent activity</h3><p>Append-only project audit ledger</p></div><button className="icon-btn push-right" title="Refresh activity" onClick={() => loadProjectData()}><RefreshCw size={15} /></button></div>{audit.length ? <div className="audit-list">{audit.slice(0, 6).map(item => <div className="audit-row" key={item.id}><span className="audit-bullet"><Activity size={12} /></span><div><b>{item.action.replaceAll('.', ' ')}</b><small>{item.entity_type} · {time(item.created_at)}</small></div><ArrowUpRight size={14} /></div>)}</div> : <div className="empty-inline"><Activity size={16} />Project actions will appear here.</div>}</section></div>

      <div className="section-heading roadmap-heading"><div><div className="eyebrow">WHAT'S NEXT</div><h3>Platform roadmap</h3><p>This milestone establishes a trustworthy local foundation.</p></div></div><div className="roadmap-cards"><RoadmapCard icon={<Bot />} title="AI requirement analysis" desc="Risk discovery and acceptance criteria review" /><RoadmapCard icon={<Code2 />} title="Source code impact" desc="Trace requirements to files, APIs, and database changes" /><RoadmapCard icon={<Cloud />} title="Integrations" desc="Postman, Jira, GitHub, Azure DevOps, and mobile" /></div>
      <div className="reconnect-bar"><div className="section-icon blue"><RefreshCw size={17} /></div><div className="reconnect-copy"><b>Moved this project to another folder?</b><span>Reconnect the repository or recover a project storage folder without overwriting saved files.</span></div><ReconnectForm onSubmit={reconnect} repo={reconnectRepo} setRepo={setReconnectRepo} storage={reconnectStorage} setStorage={setReconnectStorage} busy={busy} />
      </div>
      {!health && <div className="api-warning"><CircleHelp size={16} /><span>The frontend is open, but the backend is not responding. Start the local services with <code>scripts\start.ps1</code>.</span></div>}
    </>}
  </>
}

function ReconnectForm({ onSubmit, repo, setRepo, storage, setStorage, busy }: { onSubmit: (event: FormEvent) => void; repo: string; setRepo: (value: string) => void; storage: string; setStorage: (value: string) => void; busy: boolean }) {
  const [open, setOpen] = useState(false)
  return <div className="reconnect-control">{open ? <form onSubmit={event => { onSubmit(event); setOpen(false) }} className="reconnect-form"><input value={repo} onChange={event => setRepo(event.target.value)} placeholder="New repository folder (optional)" /><input value={storage} onChange={event => setStorage(event.target.value)} placeholder="Recovered project data folder (optional)" /><button className="secondary-btn" disabled={busy || (!repo && !storage)}>Reconnect</button><button type="button" className="icon-btn" aria-label="Cancel" onClick={() => setOpen(false)}><X size={15} /></button></form> : <button className="secondary-btn" onClick={() => setOpen(true)}><RefreshCw size={15} />Reconnect paths</button>}</div>
}
function ProfileFields({ value, onChange }: { value: ProjectProfile; onChange: (next: ProjectProfile) => void }) {
  const capabilities: Array<[string, string]> = [
    ['requirements', 'Requirement review'], ['source_analysis', 'Source analysis'],
    ['api_testing', 'API testing'], ['web_testing', 'Web testing'],
    ['mobile_testing', 'Mobile testing'], ['database_validation', 'Database validation'],
    ['evidence_reporting', 'Evidence reporting'],
  ]
  const setApi = (key: keyof ProjectProfile['api_testing'], next: string | boolean) => onChange({ ...value, api_testing: { ...value.api_testing, [key]: next } })
  return <details className="advanced-profile"><summary>Project QA profile <span>Repository, application, automation, API, database, environments &amp; capabilities</span></summary><div className="profile-form-grid">
    <label>Repository provider<select value={value.repository_provider} onChange={event => onChange({ ...value, repository_provider: event.target.value as ProjectProfile['repository_provider'] })}><option>Local</option><option>GitHub</option><option>Azure Repos</option></select></label>
    <label>Application type<select value={value.application_type} onChange={event => onChange({ ...value, application_type: event.target.value as ProjectProfile['application_type'] })}><option>Web</option><option>Mobile</option><option>Both</option></select></label>
    <label>Automation framework<input maxLength={120} value={value.automation_framework} onChange={event => onChange({ ...value, automation_framework: event.target.value })} placeholder="e.g. Playwright" /></label>
    <label>Database type<input maxLength={120} value={value.database_type} onChange={event => onChange({ ...value, database_type: event.target.value })} placeholder="e.g. SQLite" /></label>
    <label className="profile-api-enabled"><input type="checkbox" checked={value.api_testing.enabled} onChange={event => setApi('enabled', event.target.checked)} /><span>API testing configured</span></label>
    <label>API framework<input value={value.api_testing.framework || ''} onChange={event => setApi('framework', event.target.value)} placeholder="e.g. Postman" /></label>
    <label>API base URL<input value={value.api_testing.base_url || ''} onChange={event => setApi('base_url', event.target.value)} placeholder="https://qa-api.example.local" /></label>
    <label>Collection path<input value={value.api_testing.collection_path || ''} onChange={event => setApi('collection_path', event.target.value)} placeholder="Optional local collection path" /></label>
    <label>Authentication type<input value={value.api_testing.auth_type || 'None'} onChange={event => setApi('auth_type', event.target.value)} placeholder="None, OAuth, Basic…" /></label>
    <label className="profile-env-labels">Environment labels<input value={value.environment_names.join(', ')} onChange={event => onChange({ ...value, environment_names: event.target.value.split(',').map(item => item.trim()).filter(Boolean) })} placeholder="Local, Dev, QA, UAT, Staging, Prod" /></label>
    <div className="capability-field"><span>Enabled capabilities</span><div>{capabilities.map(([key, label]) => <label key={key}><input type="checkbox" checked={!!value.capabilities[key]} onChange={event => onChange({ ...value, capabilities: { ...value.capabilities, [key]: event.target.checked } })} />{label}</label>)}</div></div>
    <p className="profile-safety"><LockKeyhole size={13} />Configuration fields accept labels and endpoints only. Store passwords and tokens through Credential Manager.</p>
  </div></details>
}
function Metric({ icon, label, value, sub, tone }: { icon: ReactNode; label: string; value: string; sub: string; tone: string }) { return <div className="metric-card"><div className="metric-top"><span className={`metric-icon ${tone}`}>{icon}</span><span>{label}</span><ArrowUpRight size={15} /></div><div className="metric-value">{value}</div><div className="metric-sub">{sub}</div></div> }
function Detail({ label, value, icon }: { label: string; value: string; icon: ReactNode }) { return <div className="detail-cell"><span>{icon}{label}</span><b title={value}>{value}</b></div> }
function GitBranchIcon() { return <FolderGit2 size={14} /> }
function HealthRow({ name, detail, good }: { name: string; detail: string; good: boolean }) { return <div className="health-row"><span className={cx('health-check', good ? 'good' : 'bad')}>{good ? <Check size={12} /> : <X size={12} />}</span><div><b>{name}</b><small>{detail}</small></div><span className={cx('health-state', good ? 'good-text' : 'bad-text')}>{good ? 'Healthy' : 'Down'}</span></div> }
function RoadmapCard({ icon, title, desc }: { icon: ReactNode; title: string; desc: string }) { return <div className="roadmap-card"><div className="roadmap-card-icon">{icon}</div><div><b>{title}</b><p>{desc}</p></div><span>Not implemented yet</span></div> }

function Testing({ active, notify, mutate }: { active: Project | null; notify: (text: string, kind?: 'success' | 'error') => void; mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void> }) {
  const [sources, setSources] = useState<Source[]>([]); const [requirements, setRequirements] = useState<Requirement[]>([]); const [cases, setCases] = useState<TestCase[]>([]); const [runs, setRuns] = useState<Execution[]>([])
  const [selectedEnv, setSelectedEnv] = useState(''); const [selectedFile, setSelectedFile] = useState<File | null>(null); const [filter, setFilter] = useState('all')
  const allowedEnvs = useMemo(() => active?.environments.filter(env => env.is_allowlisted && !env.is_read_only && env.base_url) || [], [active])
  const refresh = useCallback(async () => {
    if (!active) { setSources([]); setRequirements([]); setCases([]); setRuns([]); return }
    const [sourceData, requirementData, caseData, runData] = await Promise.all([
      request<Source[]>(`/projects/${active.id}/sources`), request<Requirement[]>(`/projects/${active.id}/requirements`),
      request<TestCase[]>(`/projects/${active.id}/test-cases`), request<Execution[]>(`/projects/${active.id}/executions`),
    ])
    setSources(sourceData); setRequirements(requirementData); setCases(caseData); setRuns(runData)
    setSelectedEnv(current => allowedEnvs.some(env => env.id === current) ? current : allowedEnvs[0]?.id || '')
  }, [active, allowedEnvs])
  useEffect(() => { refresh().catch(error => notify(error instanceof Error ? error.message : 'Could not load project QA data', 'error')) }, [refresh, notify])
  async function upload(event: FormEvent) {
    event.preventDefault(); if (!active || !selectedFile) return
    const form = new FormData(); form.append('file', selectedFile)
    await mutate(() => request<Source>(`/projects/${active.id}/sources`, { method: 'POST', body: form }), 'Specification imported. Review the extracted candidates.', async () => { setSelectedFile(null); await refresh() })
  }
  async function reviewRequirement(item: Requirement, approval_status: string) {
    if (!active) return
    await mutate(() => request(`/projects/${active.id}/requirements/${item.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ approval_status }) }), approval_status === 'approved' ? 'Requirement approved.' : 'Review status saved.', refresh)
  }
  async function generate(item: Requirement) {
    if (!active) return
    await mutate(() => request(`/projects/${active.id}/requirements/${item.id}/test-cases`, { method: 'POST' }), 'Four deduplicated scenarios generated for review.', refresh)
  }
  async function reviewCase(item: TestCase, approval_status: string) {
    if (!active) return
    await mutate(() => request(`/projects/${active.id}/test-cases/${item.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ approval_status }) }), approval_status === 'approved' ? 'Test case approved.' : 'Test case review updated.', refresh)
  }
  async function runCase(item: TestCase) {
    if (!active || !selectedEnv) return
    await mutate(() => request<Execution>(`/projects/${active.id}/test-cases/${item.id}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: selectedEnv }) }), 'Safe Playwright run completed. Evidence was saved.', refresh)
  }
  const shownCases = cases.filter(item => filter === 'all' || (filter === 'auto' ? item.eligibility === 'AUTO' : item.eligibility === 'MANUAL'))
  if (!active) return <div className="empty-state panel"><div className="empty-graphic"><FolderGit2 size={28} /></div><h3>Select a project to begin</h3><p>Create a project on the Overview screen, then upload specifications and review test scenarios here.</p></div>
  return <>
    <div className="page-heading testing-heading"><div><div className="eyebrow">BLOCK 1 · TRUSTWORTHY VERTICAL SLICE</div><h2>From requirements to evidence<span className="heading-period">.</span></h2><p>Import a specification, review candidates, approve scenarios, then test an allowlisted environment.</p></div><div className="testing-summary"><div><b>{requirements.length}</b><span>requirements</span></div><div><b>{cases.length}</b><span>test cases</span></div><div><b>{runs.length}</b><span>executions</span></div></div></div>
    <div className="testing-layout"><div className="testing-main">
      <section className="panel upload-panel"><div className="panel-heading"><div className="step-number">01</div><div><h3>Import a specification</h3><p>Upload DOCX, TXT, or Markdown. Source files stay in this project's specs folder.</p></div></div><form onSubmit={upload} className="upload-drop"><input id="spec-file" type="file" accept=".docx,.txt,.md" onChange={event => setSelectedFile(event.target.files?.[0] || null)} /><label htmlFor="spec-file" className="upload-icon"><Upload size={20} /></label><div><b>{selectedFile ? selectedFile.name : 'Choose a specification file'}</b><small>{selectedFile ? `${(selectedFile.size / 1024).toFixed(0)} KB · selected` : 'DOCX, TXT, MD · up to 20 MB'}</small></div><button className="primary-btn" disabled={!selectedFile}><Upload size={15} />Import &amp; analyze</button></form>{sources.length > 0 && <div className="source-chips">{sources.slice(0, 4).map(source => <span key={source.id}><FileText size={13} />{source.file_name}<i>{source.candidate_count} candidates</i></span>)}</div>}</section>

      <section className="panel requirements-panel"><div className="panel-heading"><div className="step-number">02</div><div><h3>Review requirements</h3><p>Imported candidates stay pending until you approve them.</p></div><span className="count-chip push-right">{requirements.filter(item => item.approval_status === 'pending').length} pending</span></div>{requirements.length ? <div className="requirement-list">{requirements.map(item => <article className="requirement-card" key={item.id}><div className="requirement-meta"><span className={cx('status-badge', item.approval_status === 'approved' ? 'success' : item.approval_status === 'rejected' ? 'danger' : 'warning')}>{item.approval_status}</span><span className="tiny-tag">{item.provenance.replace('_', ' ')}</span><span className="tiny-tag">{item.category}</span>{item.page_ref && <span className="tiny-tag"><FileText size={11} />{item.page_ref}</span>}</div><p>{item.rule_text}</p><div className="requirement-bottom"><span>Actors: {item.actors.length ? item.actors.join(', ') : 'not identified'}</span><div>{item.approval_status !== 'approved' && <button className="secondary-btn small" onClick={() => reviewRequirement(item, 'approved')}><Check size={13} />Approve</button>}{item.approval_status !== 'rejected' && <button className="quiet-btn" onClick={() => reviewRequirement(item, 'rejected')}><X size={13} />Reject</button>}{item.approval_status === 'approved' && <button className="secondary-btn small" onClick={() => generate(item)}><Sparkles size={13} />Generate scenarios</button>}</div></div></article>)}</div> : <div className="empty-inline empty-centered"><FileText size={17} />No requirement candidates yet. Upload a specification above.</div>}</section>

      <section className="panel cases-panel"><div className="panel-heading"><div className="step-number">03</div><div><h3>Review test cases</h3><p>Only approved AUTO cases can run through the safe Playwright smoke runner.</p></div><div className="filter-group push-right"><button className={cx(filter === 'all' && 'selected')} onClick={() => setFilter('all')}>All</button><button className={cx(filter === 'auto' && 'selected')} onClick={() => setFilter('auto')}>AUTO</button><button className={cx(filter === 'manual' && 'selected')} onClick={() => setFilter('manual')}>MANUAL</button></div></div>{cases.length > 0 && <div className="baseline-note"><ShieldCheck size={15} /><span>A safe page-load smoke case is included with each project. Requirement-based scenarios remain manual until a supported automation is explicitly added.</span></div>}{shownCases.length ? <div className="case-list">{shownCases.map(item => <article className="case-row" key={item.id}><div className={cx('case-type-icon', item.eligibility.toLowerCase())}>{item.eligibility === 'AUTO' ? <Bot size={16} /> : <ClipboardCheck size={16} />}</div><div className="case-content"><div className="case-title-row"><b>{item.title}</b><span className={cx('tiny-tag', item.eligibility === 'AUTO' ? 'tag-blue' : '')}>{item.eligibility}</span><span className={cx('status-badge', item.approval_status === 'approved' ? 'success' : item.approval_status === 'rejected' ? 'danger' : 'warning')}>{item.approval_status}</span></div><p>{item.expected_result}</p><details><summary>Test steps ({item.steps.length})</summary><ol>{item.steps.map((step, index) => <li key={index}>{step}</li>)}</ol></details></div><div className="case-actions">{item.approval_status !== 'approved' && <button className="secondary-btn small" onClick={() => reviewCase(item, 'approved')}><Check size={13} />Approve</button>}{item.eligibility === 'AUTO' && item.approval_status === 'approved' && <button className="primary-btn small" disabled={!selectedEnv} onClick={() => runCase(item)}><ArrowUpRight size={14} />Run test</button>}{item.approval_status === 'rejected' && <button className="quiet-btn" onClick={() => reviewCase(item, 'pending')}>Reopen</button>}</div></article>)}</div> : <div className="empty-inline empty-centered">No cases match this filter.</div>}</section>
    </div>
    <aside className="testing-side"><section className="panel run-panel"><div className="panel-heading"><div className="section-icon blue"><Activity size={16} /></div><div><h3>Run environment</h3><p>Choose an approved target.</p></div></div><label className="field-label" htmlFor="run-env">ALLOWLISTED ENVIRONMENT</label><div className="select-wrap run-select"><select id="run-env" value={selectedEnv} onChange={event => setSelectedEnv(event.target.value)}><option value="">No environment available</option>{allowedEnvs.map(env => <option key={env.id} value={env.id}>{env.name} · {new URL(env.base_url!).host}</option>)}</select><ChevronDown size={14} /></div>{allowedEnvs.length ? <div className="target-ready"><span className="env-dot green" /><div><b>Target approved</b><small>{allowedEnvs.find(env => env.id === selectedEnv)?.base_url}</small></div></div> : <div className="target-blocked"><LockKeyhole size={15} /><span>Set a QA, UAT, or other non-production URL and allowlist it from Overview.</span></div>}<div className="run-rule"><ShieldCheck size={15} /><span>Prod is permanently blocked. The runner checks only HTTP status, page title, and a screenshot.</span></div></section>
      <section className="panel runs-panel"><div className="panel-heading"><div className="section-icon orange"><FileText size={16} /></div><div><h3>Recent evidence</h3><p>Immutable execution bundle</p></div><span className="count-chip push-right">{runs.length}</span></div>{runs.length ? <div className="run-history">{runs.slice(0, 6).map(run => <div className="run-history-item" key={run.id}><div className={cx('run-status', run.status.toLowerCase())}>{run.status === 'PASS' ? <Check size={13} /> : <X size={13} />}</div><div className="run-history-copy"><b>{run.status} · {run.id.slice(0, 8)}</b><small>{run.evidence.length} evidence items · DB: {run.db_check_result === 'not_configured' ? 'not configured' : 'checked read-only'}</small>{run.screenshot_path && <img className="evidence-thumb" src={`${API}/projects/${active.id}/evidence/${run.evidence.find(item => item.kind === 'screenshot')?.id}/file`} alt="Run screenshot evidence" />}{run.logs && <details className="run-logs"><summary>View runner log</summary><pre>{run.logs}</pre></details>}</div></div>)}</div> : <div className="empty-inline empty-centered">Evidence from your first run will show here.</div>}</section>
      <div className="security-note"><LockKeyhole size={16} /><div><b>Your data stays local</b><p>Specifications, generated scripts, screenshots, and audit history are stored inside runtime_data.</p></div></div>
    </aside></div>
  </>
}
