import { useCallback, useEffect, useState } from 'react'
import { request } from '../../lib/api'

type Rules = { read_requests: string[]; ignored_requests: string[] }

/** Requests a person classified from a run report: let through as "only reads data", or kept blocked as "not needed". */
export function RequestRules({ projectId, busy, notify }: {
  projectId: string
  busy: boolean
  notify: (text: string, kind?: 'success' | 'error') => void
}) {
  const [rules, setRules] = useState<Rules>({ read_requests: [], ignored_requests: [] })

  const load = useCallback(async () => {
    const profile = await request<Rules>(`/projects/${projectId}/test-profile`)
    setRules({ read_requests: profile.read_requests || [], ignored_requests: profile.ignored_requests || [] })
  }, [projectId])

  useEffect(() => { load().catch(() => {}) }, [load])

  async function remove(path: string) {
    try {
      const next = await request<Rules>(`/projects/${projectId}/test-profile/request-rules`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request: path, decision: 'clear' }),
      })
      setRules({ read_requests: next.read_requests, ignored_requests: next.ignored_requests })
      notify(`${path} removed. PIOS blocks it again and reports it when a screen sends it.`)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not remove the rule', 'error')
    }
  }

  const rows: Array<[string, string]> = [
    ...rules.read_requests.map(path => [path, 'Only reads data — let through'] as [string, string]),
    ...rules.ignored_requests.map(path => [path, 'Not needed — kept blocked'] as [string, string]),
  ]
  return <section className="setup-block nested-setup">
    <div className="setup-head"><div><h3>Requests PIOS lets through</h3>
      <p>PIOS blocks every request that might save data. Requests you marked in a run report are listed here.</p></div></div>
    {rows.length ? <ul className="request-rules">{rows.map(([path, meaning]) => <li key={path}>
      <code>{path}</code><span className="muted">{meaning}</span>
      <button className="secondary-btn" disabled={busy} onClick={() => void remove(path)}>Remove</button>
    </li>)}</ul> : <p className="muted">None yet. When a run blocks a request, its report lets you mark it.</p>}
  </section>
}
