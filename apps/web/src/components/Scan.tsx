import { useState } from 'react'
import type { ReactNode } from 'react'
import type { QaStatus } from '../lib/types'
import { scenarioTypeLabel } from '../lib/ui'

export function DoThis({ children }: { children: ReactNode }) {
  return <section className="do-this"><b>Do this:</b> {children}</section>
}

export function QaExplain({ status }: { status?: QaStatus | null }) {
  return <details className="quiet-tools qa-explain">
    <summary>What Run QA does</summary>
    <p className="qa-now">Run QA prepares work for you. It never approves or rejects anything. It is safe to click again.</p>
    <ol className="qa-steps">
      <li>Reads the uploaded document again.</li>
      <li>Sorts waiting requirements into: looks clear, heading (not a rule), and needs a closer read.</li>
      <li>Flags duplicate requirements so you can reject the extra copy.</li>
      <li>Writes draft test cases only for requirements you approved, and only the testing types that apply.</li>
      <li>Adds short numbered steps, preconditions and test data.</li>
      <li>Leaves every new test case as a draft waiting for your review.</li>
    </ol>
    {status && <p className="qa-now">Now: {status.clear_pending} clear · {status.labels_pending} headings · {status.review_count} need a closer read · {status.pending_scenarios} draft test cases waiting · {status.approved_without_cases ?? 0} approved requirements without test cases</p>}
  </details>
}

export function NumberedList({ items, empty }: { items: string[]; empty: string }) {
  if (!items.length) return <p className="quiet-status">{empty}</p>
  return <ol className="numbered-list">{items.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ol>
}

export function TypeChips({ types }: { types?: string[] }) {
  if (!types?.length) return null
  return <div className="type-chips">{types.map(type => <span className={`tiny-tag type-tag type-${type}`} key={type} title={`${scenarioTypeLabel(type)} testing applies to this requirement.`}>{scenarioTypeLabel(type)}</span>)}</div>
}

export function LoadingPanel({ title, detail }: { title: string; detail: string }) {
  return <section className="panel loading-panel" aria-live="polite">
    <div className="loading-bar" />
    <h3>{title}</h3>
    <p>{detail}</p>
  </section>
}

export function ClampText({ text, lines = 2 }: { text: string; lines?: number }) {
  const [open, setOpen] = useState(false)
  const value = text || ''
  const long = value.length > 140
  return <div className="clamp-wrap">
    <p className={open || !long ? 'clamp-open' : 'clamp-text'} style={open || !long ? undefined : { WebkitLineClamp: lines }}>{value}</p>
    {long && <button type="button" className="text-button" title={open ? 'Collapse this text.' : 'Show the full text.'} onClick={() => setOpen(current => !current)}>{open ? 'Show less' : 'Show more'}</button>}
  </div>
}

export function PriorityBadge({ value }: { value?: string | null }) {
  const priority = value || 'P3'
  const label = priority === 'P1' ? 'High priority' : priority === 'P2' ? 'Medium priority' : 'Lower priority'
  return <span className={`priority-badge ${priority.toLowerCase()}`} title={label}>{priority}</span>
}

export function ScanGroup({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  return <details className="scan-group" open>
    <summary className="scan-group-head"><b>{title}</b><span className="count-chip">{count}</span></summary>
    <div className="scan-group-body">{children}</div>
  </details>
}

export function groupBy<T>(items: T[], key: (item: T) => string) {
  const groups: { key: string; items: T[] }[] = []
  const index = new Map<string, number>()
  for (const item of items) {
    const name = key(item) || 'Unsorted'
    const found = index.get(name)
    if (found === undefined) {
      index.set(name, groups.length)
      groups.push({ key: name, items: [item] })
    } else {
      groups[found].items.push(item)
    }
  }
  return groups
}
