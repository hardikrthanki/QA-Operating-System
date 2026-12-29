import { useEffect, useMemo, useRef, useState } from 'react'
import { FileText, PlayCircle, Search } from 'lucide-react'
import { request } from '../lib/api'
import type { Project, Requirement, TestCase } from '../lib/types'
import { resultLabel, statusLabel } from '../lib/ui'
import type { Screen } from './Shell'

type Hit = { id: string; kind: 'Requirement' | 'Test case'; title: string; sub: string; screen: Screen }

export function GlobalSearch({ active, onNavigate }: { active: Project | null; onNavigate: (screen: Screen) => void }) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<{ projectId: string; requirements: Requirement[]; cases: TestCase[] } | null>(null)
  const [loading, setLoading] = useState(false)
  const boxRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => { setData(null); setQuery('') }, [active?.id])

  useEffect(() => {
    const focus = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); inputRef.current?.focus() }
    }
    document.addEventListener('keydown', focus)
    return () => document.removeEventListener('keydown', focus)
  }, [])

  useEffect(() => {
    if (!open) return
    const close = (event: MouseEvent) => { if (!boxRef.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  async function load() {
    if (!active || data?.projectId === active.id || loading) return
    setLoading(true)
    try {
      const [requirements, cases] = await Promise.all([
        request<Requirement[]>(`/projects/${active.id}/requirements`),
        request<TestCase[]>(`/projects/${active.id}/test-cases?compact=true`),
      ])
      setData({ projectId: active.id, requirements, cases })
    } catch { setData({ projectId: active.id, requirements: [], cases: [] }) }
    finally { setLoading(false) }
  }

  const hits = useMemo<Hit[]>(() => {
    const text = query.trim().toLowerCase()
    if (!text || !data) return []
    const reqHits: Hit[] = data.requirements
      .filter(item => item.approval_status !== 'rejected' && `${item.rule_text} ${item.page_ref ?? ''}`.toLowerCase().includes(text))
      .slice(0, 5)
      .map(item => ({ id: item.id, kind: 'Requirement', title: item.rule_text, sub: `${statusLabel(item.approval_status)}${item.page_ref ? ` · ${item.page_ref}` : ''}`, screen: 'requirements' }))
    const caseHits: Hit[] = data.cases
      .filter(item => item.approval_status !== 'rejected' && `${item.display_id ?? ''} ${item.title}`.toLowerCase().includes(text))
      .slice(0, 5)
      .map(item => ({ id: item.id, kind: 'Test case', title: `${item.display_id ? `${item.display_id} · ` : ''}${item.title}`, sub: item.approval_status !== 'approved' ? statusLabel(item.approval_status) : `Last result: ${resultLabel(item.last_execution_status)}`, screen: item.approval_status === 'pending' ? 'scenarios' : 'cases' }))
    return [...reqHits, ...caseHits]
  }, [query, data])

  return <div className="global-search" ref={boxRef}>
    <Search size={16} />
    <input
      ref={inputRef}
      type="search"
      value={query}
      placeholder={active ? 'Search requirements, test cases, evidence…' : 'Choose a project to search'}
      disabled={!active}
      aria-label="Search this project"
      onFocus={() => { setOpen(true); void load() }}
      onChange={event => { setQuery(event.target.value); setOpen(true) }}
      onKeyDown={event => { if (event.key === 'Escape') setOpen(false); if (event.key === 'Enter' && hits[0]) { setOpen(false); onNavigate(hits[0].screen) } }}
    />
    <kbd className="search-kbd" title="Press Ctrl + K to search">Ctrl + K</kbd>
    {open && query.trim() && <div className="search-menu" role="listbox">
      {loading && <small>Searching this project…</small>}
      {!loading && hits.length === 0 && <small>No match in {active?.name}.</small>}
      {hits.map(hit => <button key={`${hit.kind}-${hit.id}`} role="option" aria-selected="false" onClick={() => { setOpen(false); onNavigate(hit.screen) }}>
        {hit.kind === 'Requirement' ? <FileText size={15} /> : <PlayCircle size={15} />}
        <span><b>{hit.title}</b><small>{hit.kind} · {hit.sub}</small></span>
      </button>)}
    </div>}
  </div>
}
