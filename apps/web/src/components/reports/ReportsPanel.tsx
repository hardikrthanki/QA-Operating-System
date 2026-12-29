import { useCallback, useEffect, useState } from 'react'
import { Copy, Download, Eye, X } from 'lucide-react'
import { downloadFile, request } from '../../lib/api'
import type { Project } from '../../lib/types'
import { severityLabel } from '../../lib/ui'

type Card = {
  kind: 'defect' | 'improvement' | 'questions' | 'summary'
  title: string; audience: string; detail: string
  available: boolean; reason: string | null; count: number; formats: string[]
}
type Row = {
  id: string; title: string; detail: string; severity: string | null; source: string; status: string | null
  steps: string[]; environment: string | null; flow: string | null; run_id: string | null; reason: string
  decided_at: string | null; still_seen: boolean; decision: string | null; jira: string; refs?: string
}
type Preview = Card & {
  rows?: Row[]; truncated?: boolean
  facts?: Array<{ label: string; value: string }>; flows?: string[]; not_tested?: string[]
}

export function ReportsPanel({ active, notify }: { active: Project; notify: (text: string, kind?: 'success' | 'error') => void }) {
  const [cards, setCards] = useState<Card[]>([])
  const [open, setOpen] = useState<Preview | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    try { setCards(await request<Card[]>(`/projects/${active.id}/reports`)) }
    catch (error) { notify(error instanceof Error ? error.message : 'Could not load reports', 'error') }
  }, [active.id, notify])

  useEffect(() => { setOpen(null); void load() }, [load])

  async function preview(kind: Card['kind']) {
    if (open?.kind === kind) { setOpen(null); return }
    try { setOpen(await request<Preview>(`/projects/${active.id}/reports/${kind}`)) }
    catch (error) { notify(error instanceof Error ? error.message : 'Could not open the preview', 'error') }
  }

  async function download(card: Card, format: 'word' | 'csv') {
    const key = `${card.kind}-${format}`
    setBusy(key)
    const extension = format === 'word' ? 'docx' : 'csv'
    try {
      await downloadFile(`/projects/${active.id}/reports/${card.kind}/${format}`, `${active.name}-${card.kind}-report.${extension}`)
      notify(`${card.title} downloaded as ${format === 'word' ? 'Word' : 'CSV'}.`)
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Download failed', 'error')
    } finally { setBusy(null) }
  }

  async function copy(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text)
      notify(`${label} copied. Paste it into Jira.`)
    } catch {
      notify('Could not copy here. Select the text and copy it by hand.', 'error')
    }
  }

  return <section className="report-panel">
    <div className="page-heading"><div>
      <h2>Reports for sharing</h2>
      <p>Each report uses only decisions made on Findings and recorded results. Nothing is sent anywhere: you download it and share it yourself.</p>
    </div></div>
    <div className="report-grid">
      {cards.map(card => <section key={card.kind} className="nb-card report-card">
        <span className="report-audience">For {card.audience.toLowerCase()}</span>
        <h3>{card.title}</h3>
        <p>{card.detail}</p>
        <small className={card.available ? 'muted' : 'flow-warn-text'}>
          {card.available ? (card.count ? `${card.count} item(s) included` : 'Ready') : card.reason}
        </small>
        <div className="report-actions">
          <button className="secondary-btn" disabled={!card.available} onClick={() => void preview(card.kind)}><Eye size={14} />{open?.kind === card.kind ? 'Hide preview' : 'Preview'}</button>
          <button className="primary-btn" disabled={!card.available || busy !== null} onClick={() => void download(card, 'word')}><Download size={14} />{busy === `${card.kind}-word` ? 'Preparing…' : 'Word'}</button>
          {card.formats.includes('csv') && <button className="secondary-btn" disabled={!card.available || busy !== null} onClick={() => void download(card, 'csv')}>CSV</button>}
        </div>
      </section>)}
    </div>

    {open && <section className="nb-card report-preview">
      <div className="explore-run-head">
        <div><h3>{open.title} — preview</h3><small className="muted">For {open.audience.toLowerCase()} · this is what the Word file will contain</small></div>
        <button className="icon-btn" aria-label="Close preview" onClick={() => setOpen(null)}><X size={16} /></button>
      </div>

      {open.facts && <>
        <table className="report-facts"><tbody>{open.facts.map(fact => <tr key={fact.label}><th>{fact.label}</th><td>{fact.value}</td></tr>)}</tbody></table>
        <h4>Flows covered</h4>
        <ul>{(open.flows?.length ? open.flows : ['No approved flows yet.']).map(title => <li key={title}>{title}</li>)}</ul>
        <h4>What was not tested</h4>
        <ul>{(open.not_tested?.length ? open.not_tested : ['Nothing outstanding in the recorded results.']).map(note => <li key={note}>{note}</li>)}</ul>
      </>}

      {open.rows && <>
        {open.kind === 'defect' && open.rows.length > 1 && <div className="explore-actions">
          <button className="secondary-btn" onClick={() => void copy(open.rows!.map(row => row.jira).join('\n\n----------\n\n'), `All ${open.rows!.length} defects`)}><Copy size={13} />Copy all for Jira</button>
        </div>}
        {open.rows.length === 0 && <p className="muted">Nothing decided for this report yet.</p>}
        <ol className="report-rows">{open.rows.map(row => <li key={row.id}>
          <div className="findings-meta">
            {row.severity && <span className={`agent-sev sev-${row.severity}`}>{severityLabel(row.severity)}</span>}
            <span className="flow-chip">{row.source}</span>
            {row.decided_at && <small className="muted">decided {row.decided_at.slice(0, 10)}</small>}
            {!row.still_seen && <small className="muted">· not seen in the latest run</small>}
          </div>
          <b>{row.title}</b>
          {row.reason && <small className="muted">Reason: {row.reason}</small>}
          {row.refs && <small className="muted">Document reference: {row.refs}</small>}
          {(row.detail || row.steps.length > 0) && <details className="flow-more">
            <summary>Details</summary>
            {row.steps.length > 0 && <ol>{row.steps.map((step, index) => <li key={index}>{step.replace(/^\d+\.\s*/, '')}</li>)}</ol>}
            {row.detail && <p className="findings-detail">{row.detail}</p>}
          </details>}
          {open.kind === 'defect' && <div className="explore-actions">
            <button className="secondary-btn" onClick={() => void copy(row.jira, 'This defect')}><Copy size={13} />Copy for Jira</button>
          </div>}
        </li>)}</ol>
        {open.truncated && <small className="muted">Showing the first {open.rows.length} items. The Word file has all of them.</small>}
      </>}
    </section>}
  </section>
}
