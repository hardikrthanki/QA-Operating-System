import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Archive, Check, FolderGit2, KeyRound, LockKeyhole, Plus, RefreshCw, RotateCcw, X } from 'lucide-react'
import { request } from '../lib/api'
import type { Audit, CredentialStatus, Environment, Health, Project, ProjectProfile, ProjectSummary } from '../lib/types'
import { cx, hydrateProfile, profileDefaults, time } from '../lib/ui'
import type { Screen } from './Shell'
import { NextStep } from './NextStep'
import { BackupsPanel } from './Backups'
import { Websites } from './settings/Websites'
import { RequestRules } from './settings/RequestRules'

export function Setup({ active, busy, health, healthError, notify, mutate, refreshProjects, onNavigate, summary, onRunQa }: {
  active: Project | null; busy: boolean; health: Health | null; healthError: string
  summary: ProjectSummary | null
  onRunQa: () => void
  dataVersion?: number
  notify: (text: string, kind?: 'success' | 'error') => void
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  refreshProjects: (keepId?: string) => Promise<void>
  onNavigate: (screen: Screen) => void
}) {
  const [editing, setEditing] = useState(false)
  const [editName, setEditName] = useState(''); const [editDescription, setEditDescription] = useState(''); const [editRepo, setEditRepo] = useState('')
  const [editProfile, setEditProfile] = useState<ProjectProfile>(profileDefaults)
  const [reconnectRepo, setReconnectRepo] = useState(''); const [reconnectStorage, setReconnectStorage] = useState('')
  const [audit, setAudit] = useState<Audit[]>([]); const [credential, setCredential] = useState<CredentialStatus | null>(null)
  const [credentialName, setCredentialName] = useState(''); const [username, setUsername] = useState(''); const [secret, setSecret] = useState('')
  const [envDrafts, setEnvDrafts] = useState<Record<string, { url: string; allow: boolean; writes: boolean; dbPath: string }>>({})
  const emptyEnvDraft = { url: '', allow: false, writes: false, dbPath: '' }
  const updateEnvDraft = (id: string, patch: Partial<typeof emptyEnvDraft>) =>
    setEnvDrafts(current => ({ ...current, [id]: { ...emptyEnvDraft, ...current[id], ...patch } }))
  const [resetOpen, setResetOpen] = useState(false)
  const [resetConfirm, setResetConfirm] = useState('')

  const loadProjectData = useCallback(async () => {
    if (!active) { setAudit([]); setCredential(null); return }
    const [events, status] = await Promise.all([
      request<Audit[]>(`/projects/${active.id}/audit`),
      request<CredentialStatus>(`/projects/${active.id}/credentials`),
    ])
    setAudit(events); setCredential(status)
    setEnvDrafts(Object.fromEntries(active.environments.map(env => [env.id, { url: env.base_url || '', allow: env.is_allowlisted, writes: Boolean(env.allows_test_writes), dbPath: env.sqlite_db_path || '' }])))
  }, [active])

  useEffect(() => { loadProjectData().catch(() => {}) }, [loadProjectData])
  useEffect(() => { if (active && !editing) { setEditName(active.name); setEditDescription(active.description); setEditRepo(active.repo_path || ''); setEditProfile(hydrateProfile(active.profile)) } }, [active, editing])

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
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ base_url: draft.url || null, is_allowlisted: env.is_read_only ? false : draft.allow, allows_test_writes: env.is_read_only ? false : draft.writes, sqlite_db_path: draft.dbPath || null }) }), `${env.name} settings saved.`, () => refreshProjects(active.id))
  }
  async function saveCredential(event: FormEvent) {
    event.preventDefault(); if (!active) return
    await mutate(() => request(`/projects/${active.id}/credentials`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ credential_name: credentialName, username, secret }) }), 'Credential saved securely.', async () => { setSecret(''); setUsername(''); setCredentialName(''); await loadProjectData() })
  }
  async function archiveProject() {
    if (!active || !window.confirm(`Archive ${active.name}? It will remain stored on this device.`)) return
    await mutate(() => request<Project>(`/projects/${active.id}/archive`, { method: 'POST' }), 'Project archived.', async () => { await refreshProjects(''); setEditing(false) })
  }
  async function resetProject(event: FormEvent) {
    event.preventDefault()
    if (!active) return
    await mutate(
      () => request<{ cleared: Record<string, number> }>(`/projects/${active.id}/reset`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm_name: resetConfirm }),
      }),
      'Project reset. Documents, requirements, test cases, and runs were cleared; setup was kept.',
      async () => { setResetOpen(false); setResetConfirm(''); await refreshProjects(active.id); await loadProjectData() },
    )
  }

  if (!active) return <div className="empty-state panel"><div className="empty-graphic"><FolderGit2 size={28} /></div><h3>Choose a project first</h3><p>Pick a project from the switcher at the top of the menu.</p><button className="primary-btn" title="Return to the Overview." onClick={() => onNavigate('start')}>Go to Overview</button></div>

  return <>
    <div className="page-heading">
      <div>
        <h2>Project settings</h2>
        <p>Set up your test website once. PIOS remembers it and its sign-in for every test.</p>
      </div>
    </div>
    <NextStep summary={summary} screen="setup" busy={busy} onNavigate={onNavigate} onRunQa={onRunQa} />

    <Websites active={active} busy={busy} credential={credential} mutate={mutate} refreshProjects={refreshProjects}
      onCredentialsChanged={() => { loadProjectData().catch(() => {}) }} />

    <section className="panel setup-block">
      <div className="setup-head"><div><h3>Project profile</h3><p>Name, description, and where the product files live.</p></div><button className="secondary-btn" title={editing ? 'Discard the unsaved profile edits.' : 'Edit the project name, description, and profile.'} onClick={() => setEditing(!editing)}>{editing ? 'Cancel' : 'Edit profile'}</button></div>
      {editing ? <form className="form-grid compact" onSubmit={updateProject}><label>Project name<input required value={editName} onChange={event => setEditName(event.target.value)} /></label><label>Repository path<input value={editRepo} onChange={event => setEditRepo(event.target.value)} placeholder="Optional folder path" /></label><label className="span-two">Description<textarea rows={2} value={editDescription} onChange={event => setEditDescription(event.target.value)} /></label><div className="span-two"><ProfileFields value={editProfile} onChange={setEditProfile} /></div><div className="form-actions span-two"><button className="primary-btn" title="Save the project profile on this computer." disabled={busy}><Check size={15} />Save profile</button></div></form> : <div className="profile-summary">
        <div className="profile-summary-main"><div className="project-large-icon">{active.name.slice(0, 1).toUpperCase()}</div><div><h4>{active.name}</h4><p>{active.description || 'No description added yet.'}</p></div><span className={cx('status-badge', active.status === 'Archived' ? 'neutral' : 'success')}>{active.status}</span></div>
        <div className="profile-facts">
          <div><span>App type</span><b>{active.profile.application_type}</b></div>
          <div><span>Code location</span><b>{active.profile.repository_provider}{active.repo_path ? ` · ${active.repo_path}` : ''}</b></div>
          <div><span>Automation</span><b>{active.profile.automation_framework || 'Not selected yet'}</b></div>
          <div><span>Branch</span><b>{active.git_branch || 'Not linked'}{active.git_commit ? ` · ${active.git_commit.slice(0, 7)}` : ''}</b></div>
        </div>
        <p className="setup-note"><LockKeyhole size={14} />Project files stay in {active.local_storage_path}</p>
      </div>}
    </section>

    <details className="panel setup-advanced">
      <summary>Advanced settings <span className="muted">All environments, QA-TEST records, allowed requests, saved logins, local health</span></summary>
      <div className="setup-advanced-body">
        <section className="setup-block nested-setup">
          <div className="setup-head"><div><h3>Local health</h3><p>This only checks PIOS on this computer. The top bar already shows whether PIOS is running.</p></div><span className={cx('status-badge', health ? 'success' : 'danger')}>{health ? 'Ready' : 'Not ready'}</span></div>
          <div className="ready-list">
            <ReadyRow name="Local PIOS service" detail={health ? 'The app can talk to its local server.' : healthError || 'Start PIOS with Open PIOS.bat.'} good={!!health} />
            <ReadyRow name="Saved project data" detail={health?.database === 'ok' ? 'Projects and review data are stored on this computer.' : 'The local database is not available.'} good={!!health && health.database === 'ok'} />
            <ReadyRow name="Password vault" detail={credential?.available ? 'Login secrets can be stored in Windows Credential Manager.' : credential?.message || 'Checking the password vault.'} good={!!credential?.available} />
          </div>
        </section>

        <section className="setup-block nested-setup">
          <div className="setup-head"><div><h3>All environments</h3><p>Every website slot, including ones not in use. Production stays blocked. Turn on QA-TEST records only for a test system.</p></div></div>
          <div className="env-cards">{active.environments.map(env => <article className="env-card" key={env.id}>
            <div className="env-card-top"><b>{env.name}</b><span className={cx('status-badge', env.is_read_only ? 'danger' : env.is_allowlisted ? 'success' : 'neutral')}>{env.is_read_only ? 'Never used' : env.is_allowlisted ? 'Allowed' : 'Not allowed yet'}</span></div>
            <input aria-label={`${env.name} base URL`} value={envDrafts[env.id]?.url || ''} onChange={event => updateEnvDraft(env.id, { url: event.target.value })} placeholder="https://qa.example.local" disabled={env.is_read_only} />
            <input aria-label={`${env.name} SQLite database path`} value={envDrafts[env.id]?.dbPath || ''} onChange={event => updateEnvDraft(env.id, { dbPath: event.target.value })} placeholder="Optional local SQLite path for a read-only check" disabled={env.is_read_only} />
            <div className="env-card-actions">
              <label className="switch-label"><input type="checkbox" checked={envDrafts[env.id]?.allow || false} disabled={env.is_read_only || !envDrafts[env.id]?.url} onChange={event => updateEnvDraft(env.id, { allow: event.target.checked })} /><span className="switch" /><span>{envDrafts[env.id]?.allow ? 'Allow this URL' : 'Keep blocked'}</span></label>
              <label className="switch-label" title="Only for a test/sandbox system. Writing flows may then save data, and every save must carry the QA-TEST marker or target a record created in the same run."><input type="checkbox" checked={envDrafts[env.id]?.writes || false} disabled={env.is_read_only || !envDrafts[env.id]?.allow} onChange={event => updateEnvDraft(env.id, { writes: event.target.checked })} /><span className="switch" /><span>{envDrafts[env.id]?.writes ? 'May create QA-TEST records' : 'No test writes'}</span></label>
              <button className="secondary-btn" title={env.is_read_only ? 'Production stays blocked and cannot be saved as a test website.' : `Save the ${env.name} URL and whether PIOS may open it.`} onClick={() => saveEnvironment(env)} disabled={busy || env.is_read_only}>Save</button>
            </div>
          </article>)}</div>
        </section>

        <RequestRules projectId={active.id} busy={busy} notify={notify} />

        <section className="setup-block nested-setup">
          <div className="setup-head"><div><h3>Saved logins</h3><p>Username-and-password logins for sites without OTP. Secrets stay in Windows Credential Manager.</p></div></div>
          {credential?.credential_names.length ? <div className="credential-list">{credential.credential_names.map(item => <span className="credential-chip" key={item}><KeyRound size={13} />{item}<i>Stored securely</i></span>)}</div> : <div className="empty-inline"><LockKeyhole size={16} />No login details saved yet.</div>}
          <form className="credential-form" onSubmit={saveCredential}><input required aria-label="Credential name" placeholder="Label, e.g. QA login" value={credentialName} onChange={event => setCredentialName(event.target.value)} /><input required aria-label="Username" placeholder="Username" value={username} onChange={event => setUsername(event.target.value)} /><input required type="password" autoComplete="new-password" aria-label="Secret" placeholder="Password or token" value={secret} onChange={event => setSecret(event.target.value)} /><button className="secondary-btn" title={credential?.available ? 'Store this login in Windows Credential Manager.' : 'The password vault is not available yet.'} disabled={busy || !credential?.available}><Plus size={15} />Save login</button></form>
        </section>
      </div>
    </details>

    <details className="panel setup-advanced">
      <summary>Backups and restore</summary>
      <div className="setup-advanced-body">
        <BackupsPanel notify={notify} onRestored={async () => { await refreshProjects(active.id); await loadProjectData() }} />
      </div>
    </details>

    <details className="panel setup-advanced">
      <summary>More project tools</summary>
      <div className="setup-advanced-body">
        <p>Use these only if the project folder moved, or if you want to hide the project.</p>
        <form onSubmit={reconnect} className="reconnect-form"><input value={reconnectRepo} onChange={event => setReconnectRepo(event.target.value)} placeholder="New repository folder (optional)" /><input value={reconnectStorage} onChange={event => setReconnectStorage(event.target.value)} placeholder="Recovered project data folder (optional)" /><button className="secondary-btn" title="Reconnect moved project folders without overwriting saved files." disabled={busy || (!reconnectRepo && !reconnectStorage)}><RefreshCw size={15} />Reconnect paths</button></form>
        <div className="setup-danger-actions">
          <button type="button" className="danger-link" title="Clear uploaded documents, requirements, test cases, and runs while keeping project setup." onClick={() => { setResetOpen(open => !open); setResetConfirm('') }}><RotateCcw size={14} />Reset project</button>
          <button type="button" className="danger-link" title="Hide this project from the active list. The saved data stays on this computer." onClick={archiveProject} disabled={active.status === 'Archived'}><Archive size={14} />Archive project</button>
        </div>
        {resetOpen && <form className="reset-box" onSubmit={resetProject}>
          <b>Reset {active.name} to an empty project?</b>
          <p>This permanently clears uploaded documents, requirements, test cases, runs, and evidence files. Your project profile, environments, and saved logins stay intact. To be able to undo it, make a backup first under Backups and restore.</p>
          <div className="reset-row">
            <input aria-label="Type project name to confirm reset" placeholder={`Type "${active.name}" to confirm`} value={resetConfirm} onChange={event => setResetConfirm(event.target.value)} />
            <button type="submit" className="danger-btn" disabled={busy || resetConfirm.trim() !== active.name.trim()}>Reset project now</button>
            <button type="button" className="secondary-btn" onClick={() => { setResetOpen(false); setResetConfirm('') }}>Cancel</button>
          </div>
        </form>}
        {audit.length > 0 && <div className="audit-list">{audit.slice(0, 5).map(item => <div className="audit-row" key={item.id}><div><b>{item.action.replaceAll('.', ' ')}</b><small>{item.entity_type} · {time(item.created_at)}</small></div></div>)}</div>}
      </div>
    </details>
  </>
}

function ReadyRow({ name, detail, good }: { name: string; detail: string; good: boolean }) {
  return <div className="health-row"><span className={cx('health-check', good ? 'good' : 'bad')}>{good ? <Check size={12} /> : <X size={12} />}</span><div><b>{name}</b><small>{detail}</small></div><span className={cx('health-state', good ? 'good-text' : 'bad-text')}>{good ? 'Ready' : 'Needs attention'}</span></div>
}

function ProfileFields({ value, onChange }: { value: ProjectProfile; onChange: (next: ProjectProfile) => void }) {
  const capabilities: Array<[string, string]> = [
    ['requirements', 'Requirement review'], ['source_analysis', 'Source analysis'],
    ['api_testing', 'API testing'], ['web_testing', 'Web testing'],
    ['mobile_testing', 'Mobile testing'], ['database_validation', 'Database validation'],
    ['evidence_reporting', 'Evidence reporting'],
  ]
  const setApi = (key: keyof ProjectProfile['api_testing'], next: string | boolean) => onChange({ ...value, api_testing: { ...value.api_testing, [key]: next } })
  return <details className="advanced-profile"><summary>More project details <span>Automation, API, database, and capabilities</span></summary><div className="profile-form-grid">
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
