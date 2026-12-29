import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Globe, LogIn, Plus, X } from 'lucide-react'
import { request } from '../../lib/api'
import type { CredentialStatus, Environment, Project } from '../../lib/types'
import { cx } from '../../lib/ui'

export type SessionInfo = {
  saved: boolean
  saved_at: string | null
  capturing: boolean
  message?: string
  expires_at?: string | null
  expired?: boolean
}

type SignIn = 'browser' | 'password' | 'none'

// Slots offered for a new website, most common first. Production is never offered.
const ORDER = ['UAT', 'QA', 'Staging', 'Dev', 'Local']
const JSON_HEADERS = { 'Content-Type': 'application/json' }

function slotRank(env: Environment) {
  const i = ORDER.indexOf(env.name)
  return i < 0 ? ORDER.length : i
}

function clock(iso: string) {
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
}

/** One-time website setup and a plain sign-in status for every website PIOS may open. */
export function Websites({ active, busy, credential, mutate, refreshProjects, onCredentialsChanged }: {
  active: Project
  busy: boolean
  credential: CredentialStatus | null
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  refreshProjects: (keepId?: string) => Promise<void>
  onCredentialsChanged: () => void
}) {
  const sites = active.environments.filter(env => !env.is_read_only && env.is_allowlisted && env.base_url)
  const free = active.environments.filter(env => !env.is_read_only && !(env.is_allowlisted && env.base_url)).sort((a, b) => slotRank(a) - slotRank(b))
  const logins = credential?.credential_names || []

  const [sessions, setSessions] = useState<Record<string, SessionInfo>>({})
  const [adding, setAdding] = useState(false)
  const [slot, setSlot] = useState('')
  const [url, setUrl] = useState('')
  const [signIn, setSignIn] = useState<SignIn>('browser')
  const [loginName, setLoginName] = useState('Tester')
  const [username, setUsername] = useState('')
  const [secret, setSecret] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [editUrl, setEditUrl] = useState('')

  const siteIds = sites.map(env => env.id).join(',')
  const loadSessions = useCallback(async () => {
    const ids = siteIds ? siteIds.split(',') : []
    const infos = await Promise.all(ids.map(id => request<SessionInfo>(`/projects/${active.id}/environments/${id}/session`)
      .then(info => [id, info] as const)
      .catch(() => [id, { saved: false, saved_at: null, capturing: false }] as const)))
    setSessions(Object.fromEntries(infos))
  }, [active.id, siteIds])

  useEffect(() => { loadSessions().catch(() => {}) }, [loadSessions])

  useEffect(() => {
    const capturing = Object.entries(sessions).filter(([, info]) => info.capturing).map(([id]) => id)
    if (!capturing.length) return
    const timer = window.setInterval(async () => {
      const updates = await Promise.all(capturing.map(id => request<SessionInfo>(`/projects/${active.id}/environments/${id}/session`).then(info => [id, info] as const).catch(() => null)))
      setSessions(current => {
        const next = { ...current }
        for (const item of updates) if (item) next[item[0]] = item[1]
        return next
      })
    }, 1500)
    return () => window.clearInterval(timer)
  }, [active.id, sessions])

  const showForm = adding || (!sites.length && free.length > 0)
  useEffect(() => {
    if (showForm && !free.some(env => env.id === slot)) setSlot(free[0]?.id || '')
  }, [showForm, free, slot])

  async function addWebsite(event: FormEvent) {
    event.preventDefault()
    const env = active.environments.find(item => item.id === slot)
    if (!env) return
    const address = url.trim()
    await mutate(async () => {
      await request(`/projects/${active.id}/environments/${env.id}`, {
        method: 'PATCH', headers: JSON_HEADERS,
        body: JSON.stringify({ base_url: address, is_allowlisted: true, allows_test_writes: Boolean(env.allows_test_writes), sqlite_db_path: env.sqlite_db_path || null }),
      })
      if (signIn === 'password') {
        await request(`/projects/${active.id}/credentials`, {
          method: 'POST', headers: JSON_HEADERS,
          body: JSON.stringify({ credential_name: loginName.trim(), username: username.trim(), secret }),
        })
      }
      if (signIn === 'browser') await request(`/projects/${active.id}/environments/${env.id}/session/capture`, { method: 'POST' })
    }, signIn === 'browser'
      ? `${env.name} saved. A browser window opened: sign in there, then click "Done — save sign-in" here.`
      : `${env.name} saved. Every test will use it.`, async () => {
      setAdding(false); setUrl(''); setUsername(''); setSecret('')
      await refreshProjects(active.id)
      if (signIn === 'password') onCredentialsChanged()
    })
  }

  async function startSignIn(env: Environment) {
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}/session/capture`, { method: 'POST' }),
      'A browser window opened. Sign in there (email, OTP or SSO), then click "Done — save sign-in" here.',
      () => setSessions(current => ({ ...current, [env.id]: { ...(current[env.id] || { saved: false, saved_at: null }), capturing: true } })))
  }
  async function finishSignIn(env: Environment) {
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}/session/stop`, { method: 'POST' }), 'Saving the sign-in…', async () => {
      for (let i = 0; i < 10; i += 1) {
        const info = await request<SessionInfo>(`/projects/${active.id}/environments/${env.id}/session`).catch(() => null)
        if (info && !info.capturing) { setSessions(current => ({ ...current, [env.id]: info })); return }
        await new Promise(resolve => window.setTimeout(resolve, 1000))
      }
      await loadSessions()
    })
  }
  async function removeSignIn(env: Environment) {
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}/session`, { method: 'DELETE' }), `${env.name} sign-in removed.`, () => { void loadSessions() })
  }
  async function saveAddress(env: Environment) {
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}`, {
      method: 'PATCH', headers: JSON_HEADERS,
      body: JSON.stringify({ base_url: editUrl.trim(), is_allowlisted: true, allows_test_writes: Boolean(env.allows_test_writes), sqlite_db_path: env.sqlite_db_path || null }),
    }), `${env.name} address saved.`, async () => { setEditing(null); await refreshProjects(active.id) })
  }
  async function stopUsing(env: Environment) {
    if (!window.confirm(`Stop using ${env.name} (${env.base_url})? Tests will no longer open it. You can add it again later.`)) return
    await mutate(() => request(`/projects/${active.id}/environments/${env.id}`, {
      method: 'PATCH', headers: JSON_HEADERS,
      body: JSON.stringify({ base_url: env.base_url, is_allowlisted: false, allows_test_writes: false, sqlite_db_path: env.sqlite_db_path || null }),
    }), `${env.name} is no longer used by tests.`, () => refreshProjects(active.id))
  }

  function status(env: Environment) {
    const info = sessions[env.id]
    if (info?.capturing) return {
      tone: 'warning', text: 'Sign-in window is open. Finish signing in there (email, OTP or SSO), then click Done.',
      actions: <button className="primary-btn" disabled={busy} onClick={() => void finishSignIn(env)}>Done — save sign-in</button>,
    }
    if (info?.saved && info.expired) return {
      tone: 'danger', text: 'Sign-in expired: the site signed PIOS out. Sign in again before the next test.',
      actions: <button className="primary-btn" disabled={busy} onClick={() => void startSignIn(env)}><LogIn size={14} />Sign in again</button>,
    }
    if (info?.saved) return {
      tone: 'success',
      text: `Signed in${info.expires_at ? ` · valid until about ${clock(info.expires_at)}; each test run extends it` : ''}.`,
      actions: <>
        <button className="secondary-btn" disabled={busy} onClick={() => void startSignIn(env)}>Sign in again</button>
        <button className="secondary-btn" disabled={busy} onClick={() => void removeSignIn(env)}>Remove sign-in</button>
      </>,
    }
    if (logins.length) return {
      tone: 'success', text: `Tests sign in with a saved login (${logins.join(', ')}).`,
      actions: <button className="secondary-btn" disabled={busy} onClick={() => void startSignIn(env)}>Use OTP / SSO sign-in instead</button>,
    }
    return {
      tone: 'neutral', text: info?.message && !info.saved ? info.message : 'No sign-in saved. If this site needs a login, sign in once.',
      actions: <button className="secondary-btn" disabled={busy} onClick={() => void startSignIn(env)}><LogIn size={14} />Sign in once</button>,
    }
  }

  return <section className="panel setup-block">
    <div className="setup-head">
      <div><h3>Your test websites</h3><p>Set up a website once. PIOS remembers the address and sign-in and uses them for every test.</p></div>
      {sites.length > 0 && free.length > 0 && !showForm && <button className="secondary-btn" onClick={() => setAdding(true)}><Plus size={15} />Add another website</button>}
    </div>

    {sites.length > 0 && <div className="site-list">{sites.map(env => {
      const state = status(env)
      return <article className="site-card" key={env.id}>
        <div className="site-card-top">
          <Globe size={16} />
          <div className="site-card-name"><b>{env.name}</b>
            {editing === env.id ? <span className="site-edit">
              <input aria-label={`${env.name} address`} value={editUrl} onChange={event => setEditUrl(event.target.value)} />
              <button className="secondary-btn" disabled={busy || !editUrl.trim()} onClick={() => void saveAddress(env)}>Save</button>
              <button className="secondary-btn" onClick={() => setEditing(null)}>Cancel</button>
            </span> : <small>{env.base_url}</small>}
          </div>
          {editing !== env.id && <div className="site-card-links">
            <button className="link-btn" onClick={() => { setEditing(env.id); setEditUrl(env.base_url || '') }}>Change address</button>
            <button className="link-btn" onClick={() => void stopUsing(env)}>Stop using</button>
          </div>}
        </div>
        <div className={cx('site-signin', `tone-${state.tone}`)}>
          <span>{state.text}</span>
          <div className="site-actions">{state.actions}</div>
        </div>
        <small className="muted">{env.allows_test_writes ? 'Tests that save data may create QA-TEST records here.' : 'Read-only: tests never save data here.'}</small>
      </article>
    })}</div>}

    {showForm && <form className="site-form" onSubmit={addWebsite}>
      <div className="site-form-head"><b>{sites.length ? 'Add another website' : 'Add your test website'}</b>
        {sites.length > 0 && <button type="button" className="link-btn" onClick={() => setAdding(false)}><X size={14} />Cancel</button>}</div>
      <label>Website address<input required type="url" placeholder="https://uat.example.com" value={url} onChange={event => setUrl(event.target.value)} /></label>
      <label>Which system is it?<select value={slot} onChange={event => setSlot(event.target.value)}>
        {free.map(env => <option key={env.id} value={env.id}>{env.name}</option>)}
      </select><small className="muted">Production is never tested.</small></label>
      <fieldset className="site-signin-pick">
        <legend>How do you sign in to it?</legend>
        <label><input type="radio" checked={signIn === 'browser'} onChange={() => setSignIn('browser')} /> Email with OTP, SSO, or anything else: I sign in once in a browser window</label>
        <label><input type="radio" checked={signIn === 'password'} onChange={() => setSignIn('password')} /> Username and password</label>
        <label><input type="radio" checked={signIn === 'none'} onChange={() => setSignIn('none')} /> No sign-in needed</label>
      </fieldset>
      {signIn === 'password' && <div className="site-password">
        <label>Name for this login<input required value={loginName} onChange={event => setLoginName(event.target.value)} placeholder="e.g. Admin" /></label>
        <label>Username<input required value={username} onChange={event => setUsername(event.target.value)} autoComplete="off" /></label>
        <label>Password<input required type="password" value={secret} onChange={event => setSecret(event.target.value)} autoComplete="new-password" /></label>
        <small className="muted">Stored in Windows Credential Manager, never in PIOS files.</small>
      </div>}
      <div className="form-actions"><button className="primary-btn" disabled={busy || !slot || !url.trim() || (signIn === 'password' && !credential?.available)}>
        {signIn === 'browser' ? 'Save and sign in' : 'Save website'}</button></div>
    </form>}

    {!sites.length && !free.length && <p className="muted">Every website slot is in use or blocked. Change one under Advanced settings.</p>}
  </section>
}
