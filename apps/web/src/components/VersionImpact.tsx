import { useCallback, useEffect, useState } from 'react'
import { GitCompare } from 'lucide-react'
import { request } from '../lib/api'
import type { ImpactItem, Project, SourceImpact } from '../lib/types'
import { cx, statusLabel, time } from '../lib/ui'

const tabs = [
  { id: 'changed', label: 'Changed' },
  { id: 'removed', label: 'Removed' },
  { id: 'added', label: 'New' },
] as const

type ImpactTab = typeof tabs[number]['id']

const actionLabels: Record<string, string> = {
  use_new: 'Used the new wording',
  keep_old: 'Kept the old wording',
  retire: 'Retired',
  keep: 'Kept',
}

export function VersionImpact({ active, sourceId, mutate, onChanged }: {
  active: Project
  sourceId: string
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  onChanged: () => Promise<void>
}) {
  const [impact, setImpact] = useState<SourceImpact | null>(null)
  const [tab, setTab] = useState<ImpactTab>('changed')
  const load = useCallback(async () => {
    setImpact(await request<SourceImpact | null>(`/projects/${active.id}/sources/${sourceId}/impact`))
  }, [active.id, sourceId])
  useEffect(() => { load().catch(() => setImpact(null)) }, [load])
  if (!impact) return null

  const items = impact.items.filter(item => item.kind === tab)
  const affected = impact.items.filter(item => item.status === 'open').reduce((sum, item) => sum + item.affected_cases.length, 0)

  async function resolve(item: ImpactItem, action: string) {
    const message = action === 'use_new' ? 'New wording approved. Old test cases were rejected and new ones generated.'
      : action === 'keep_old' ? 'Old wording kept. The new wording was rejected.'
      : action === 'retire' ? 'Requirement retired. Its test cases were rejected.'
      : 'Requirement kept in this version.'
    await mutate(() => request<SourceImpact>(`/projects/${active.id}/sources/${sourceId}/impact/${item.id}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) }), message, async result => { setImpact(result); await onChanged() })
  }

  return <section className="panel impact-panel">
    <div className="panel-heading">
      <div><h3><GitCompare size={16} />What changed since {impact.previous_file_name}</h3><p>Compared {time(impact.compared_at)}. Unchanged requirements kept their approval and test cases. {impact.open ? `${impact.open} change${impact.open === 1 ? ' needs' : 's need'} a decision, affecting ${affected} existing test case${affected === 1 ? '' : 's'}.` : 'Every change has been decided.'}</p></div>
      {impact.open > 0 && <span className="status-badge warning push-right">{impact.open} pending review</span>}
    </div>
    <div className="impact-counts">
      <div><b>{impact.counts.unchanged}</b><span>Unchanged</span></div>
      <div className="warn"><b>{impact.counts.changed}</b><span>Changed</span></div>
      <div className="bad"><b>{impact.counts.removed}</b><span>Removed</span></div>
      <div className="info"><b>{impact.counts.added}</b><span>New</span></div>
    </div>
    <div className="filter-group impact-tabs">{tabs.map(item => <button key={item.id} className={cx(tab === item.id && 'selected')} onClick={() => setTab(item.id)}>{item.label} ({impact.items.filter(value => value.kind === item.id).length})</button>)}</div>
    {items.length ? <ol className="impact-list">{items.map(item => <li key={item.id} className={cx(item.status === 'resolved' && 'resolved')}>
      {item.kind === 'changed' && <div className="impact-diff">
        <div><span className="eyebrow">Before · {item.old?.page_ref || 'no reference'}</span><p className="old">{item.old?.rule_text}</p></div>
        <div><span className="eyebrow">Now · {item.new?.page_ref || 'no reference'}</span><p className="new">{item.new?.rule_text}</p></div>
      </div>}
      {item.kind === 'removed' && <div><span className="eyebrow">{item.old?.page_ref || 'No reference'} · {statusLabel(item.old?.approval_status || '')}</span><p className="old">{item.old?.rule_text}</p></div>}
      {item.kind === 'added' && <div><span className="eyebrow">{item.new?.page_ref || 'No reference'} · {statusLabel(item.new?.approval_status || '')}</span><p className="new">{item.new?.rule_text}</p></div>}
      <div className="impact-foot">
        {item.kind !== 'added' && <span className="muted-note">{item.affected_cases.length} test case{item.affected_cases.length === 1 ? '' : 's'} affected ({item.affected_approved} approved){item.similarity ? ` · ${Math.round(item.similarity * 100)}% similar` : ''}</span>}
        {item.kind === 'added' && <span className="muted-note">Review it in Requirements like any new rule.</span>}
        {item.status === 'resolved' ? <span className="status-badge success">{actionLabels[item.action || ''] || 'Resolved'}{item.cases_created ? ` · ${item.cases_created} new cases` : ''}{item.cases_rejected ? ` · ${item.cases_rejected} cases rejected` : ''}</span>
          : item.kind === 'changed' ? <div className="editor-actions"><button className="primary-btn" title="Approve the new wording, reject the old requirement and its test cases, and generate new test cases." onClick={() => resolve(item, 'use_new')}>Use new wording</button><button className="secondary-btn" title="Keep the old requirement and its test cases; reject the new wording." onClick={() => resolve(item, 'keep_old')}>Keep old</button></div>
          : item.kind === 'removed' ? <div className="editor-actions"><button className="primary-btn" title="The rule is gone from the document: reject it and its test cases." onClick={() => resolve(item, 'retire')}>Retire</button><button className="secondary-btn" title="Keep this requirement even though the new document no longer mentions it." onClick={() => resolve(item, 'keep')}>Keep</button></div>
          : null}
      </div>
    </li>)}</ol> : <div className="empty-inline">Nothing {tab === 'added' ? 'new' : tab} in this version.</div>}
  </section>
}
