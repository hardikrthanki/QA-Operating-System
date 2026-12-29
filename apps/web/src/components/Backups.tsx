import { useCallback, useEffect, useState } from 'react'
import { DatabaseBackup, ShieldCheck } from 'lucide-react'
import { request } from '../lib/api'
import { cx, time } from '../lib/ui'

type BackupInfo = {
  name: string; size: number; readable: boolean; created_at?: string; pios_version?: string
  database_revision?: string | null; rows?: Record<string, number>; file_count?: number; project_files?: number
  verification?: Verification
}
type Verification = { ok: boolean; checked: number; problems: string[] }
type RestoreResult = { restored: string; safety_backup: string; previous_projects_moved_to: string | null; schema_problems: string[] }

const megabytes = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`

// Covers all of PIOS on this computer (every project), so it sits apart from the per-project reset.
export function BackupsPanel({ notify, onRestored }: { notify: (text: string, kind?: 'success' | 'error') => void; onRestored: () => Promise<void> }) {
  const [backups, setBackups] = useState<BackupInfo[]>([])
  const [backupDir, setBackupDir] = useState('')
  const [loadError, setLoadError] = useState('')
  const [working, setWorking] = useState('')
  const [checks, setChecks] = useState<Record<string, Verification>>({})
  const [restoreName, setRestoreName] = useState('')
  const [confirm, setConfirm] = useState('')

  const load = useCallback(async () => {
    try {
      const data = await request<{ backup_dir: string; backups: BackupInfo[] }>('/backups')
      setBackups(data.backups); setBackupDir(data.backup_dir); setLoadError('')
    } catch (error) { setLoadError(error instanceof Error ? error.message : 'Could not load backups') }
  }, [])
  useEffect(() => { void load() }, [load])

  async function run<T>(label: string, work: () => Promise<T>, done: (result: T) => void) {
    setWorking(label)
    try { done(await work()) }
    catch (error) { notify(error instanceof Error ? error.message : `${label} failed`, 'error') }
    finally { setWorking(''); void load() }
  }

  const createBackup = () => run('Backing up', () => request<BackupInfo>('/backups', { method: 'POST' }), info => {
    if (info.verification) setChecks(current => ({ ...current, [info.name]: info.verification! }))
    notify(info.verification?.ok ? `Backup saved and verified: ${info.name}` : `Backup saved but verification found problems: ${info.verification?.problems[0] || ''}`, info.verification?.ok ? 'success' : 'error')
  })
  const verify = (name: string) => run('Verifying', () => request<Verification>(`/backups/${name}/verify`, { method: 'POST' }), result => {
    setChecks(current => ({ ...current, [name]: result }))
    notify(result.ok ? `${name}: all ${result.checked} files match.` : `${name}: ${result.problems[0]}`, result.ok ? 'success' : 'error')
  })
  const restore = () => run('Restoring', () => request<RestoreResult>(`/backups/${restoreName}/restore`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm }) }), async result => {
    setRestoreName(''); setConfirm('')
    notify(result.schema_problems.length ? `Restored, but the database needs attention: ${result.schema_problems[0]}` : `Restored ${result.restored}. The state before restoring was saved as ${result.safety_backup}.`, result.schema_problems.length ? 'error' : 'success')
    await onRestored()
  })

  return <section className="setup-block nested-setup">
    <div className="setup-head">
      <div><h3>Backups and restore</h3><p>One backup holds the whole PIOS database, every project's files, and all evidence. Each backup is checked file by file right after it is made.</p></div>
      <button type="button" className="primary-btn" disabled={Boolean(working)} onClick={createBackup}><DatabaseBackup size={15} />{working === 'Backing up' ? 'Backing up…' : 'Back up now'}</button>
    </div>
    {loadError && <div className="load-error" role="alert"><div><b>Couldn't load backups</b><span>{loadError}</span></div><button type="button" className="secondary-btn" onClick={() => void load()}>Retry</button></div>}
    {backupDir && <p className="setup-note">Saved in {backupDir}. Copy backups to another drive too, so a disk failure cannot take both.</p>}
    {!loadError && backups.length === 0 && <div className="empty-inline">No backups yet.</div>}
    {backups.length > 0 && <div className="audit-list">{backups.map(item => {
      const check = checks[item.name]
      return <div className="audit-row" key={item.name}>
        <div>
          <b>{item.name}</b>
          <small>{item.readable ? `${item.created_at ? time(item.created_at) : ''} · ${megabytes(item.size)} · ${item.rows?.projects ?? 0} projects, ${item.rows?.executions ?? 0} runs, ${item.project_files ?? 0} project files` : 'Unreadable: this file is not a valid PIOS backup'}</small>
          {check && <small className={cx(check.ok ? 'outcome-inserted' : 'agent-blocked')}>{check.ok ? `Verified: all ${check.checked} files match` : `Problem: ${check.problems.join(' ')}`}</small>}
        </div>
        <div className="heading-actions">
          <button type="button" className="secondary-btn" disabled={Boolean(working) || !item.readable} onClick={() => verify(item.name)}><ShieldCheck size={14} />Verify</button>
          <button type="button" className="danger-link" disabled={Boolean(working) || !item.readable} onClick={() => { setRestoreName(item.name); setConfirm('') }}>Restore…</button>
        </div>
      </div>
    })}</div>}
    {restoreName && <div className="reset-box">
      <b>Restore {restoreName}?</b>
      <p>This replaces all PIOS data on this computer (every project) with this backup. PIOS first saves a backup of the current state and moves the current project files aside, so you can go back. Stop any running exploration or Live QA run first.</p>
      <div className="reset-row">
        <input aria-label="Type RESTORE to confirm" placeholder='Type "RESTORE" to confirm' value={confirm} onChange={event => setConfirm(event.target.value)} />
        <button type="button" className="danger-btn" disabled={Boolean(working) || confirm.trim() !== 'RESTORE'} onClick={restore}>{working === 'Restoring' ? 'Restoring…' : 'Restore now'}</button>
        <button type="button" className="secondary-btn" onClick={() => { setRestoreName(''); setConfirm('') }}>Cancel</button>
      </div>
    </div>}
  </section>
}
