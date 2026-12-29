import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, X } from 'lucide-react'
import type { TestCase } from '../lib/types'
import { cx, scenarioTypeLabel } from '../lib/ui'

export type RunStatus = 'PASS' | 'FAIL' | 'BLOCKED' | 'SKIPPED'
export type RunCounts = Record<RunStatus, number>

const RESULT_LABEL: Record<RunStatus, string> = { PASS: 'Passed', FAIL: 'Failed', BLOCKED: 'Blocked', SKIPPED: 'Skipped' }
const RESULT_KEY: Record<string, RunStatus> = { p: 'PASS', f: 'FAIL', b: 'BLOCKED', s: 'SKIPPED' }
const emptyCounts = (): RunCounts => ({ PASS: 0, FAIL: 0, BLOCKED: 0, SKIPPED: 0 })

/**
 * Run mode: one approved test case at a time. Press P / F / B / S to record a result;
 * PIOS saves it and moves to the next case. Failed and Blocked need a note; Passed and Skipped do not.
 */
export function RunMode({ queue, caseLabel, envName, onRecord, onClose }: {
  queue: TestCase[]
  caseLabel: (item: TestCase) => string
  envName: string
  onRecord: (item: TestCase, status: RunStatus, notes: string) => Promise<void>
  onClose: (counts: RunCounts) => void
}) {
  const [index, setIndex] = useState(0)
  const [notes, setNotes] = useState('')
  const [pending, setPending] = useState<RunStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [counts, setCounts] = useState<RunCounts>(emptyCounts)
  const noteRef = useRef<HTMLTextAreaElement>(null)

  const item = queue[index]
  const finished = index >= queue.length
  const recorded = counts.PASS + counts.FAIL + counts.BLOCKED + counts.SKIPPED

  function moveTo(next: number) {
    setIndex(Math.max(0, Math.min(next, queue.length)))
    setNotes('')
    setPending(null)
    setError('')
  }

  async function record(status: RunStatus) {
    if (!item || busy) return
    if ((status === 'FAIL' || status === 'BLOCKED') && !notes.trim()) {
      setPending(status)
      setError(`Write what went wrong, then press Ctrl+Enter or click ${RESULT_LABEL[status]} again.`)
      noteRef.current?.focus()
      return
    }
    setBusy(true)
    setError('')
    try {
      await onRecord(item, status, notes.trim())
      setCounts(current => ({ ...current, [status]: current[status] + 1 }))
      moveTo(index + 1)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not save this result. Try again.')
    } finally {
      setBusy(false)
    }
  }

  // Keyboard shortcuts. While a text box has focus, only Ctrl+Enter and Esc act.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null
      const typing = target instanceof HTMLTextAreaElement || target instanceof HTMLInputElement || target instanceof HTMLSelectElement
      if (event.key === 'Escape') { event.preventDefault(); onClose(counts); return }
      if (typing) {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && pending) { event.preventDefault(); void record(pending) }
        return
      }
      if (event.ctrlKey || event.metaKey || event.altKey || finished) return
      const key = event.key.toLowerCase()
      if (RESULT_KEY[key]) { event.preventDefault(); void record(RESULT_KEY[key]) }
      else if (event.key === 'ArrowRight' || key === 'n') { event.preventDefault(); moveTo(index + 1) }
      else if (event.key === 'ArrowLeft') { event.preventDefault(); moveTo(index - 1) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (finished) {
    return <div className="run-mode-overlay" role="dialog" aria-modal="true" aria-label="Run finished">
      <div className="run-mode run-mode-done">
        <h2>{queue.length === 0 ? 'Nothing to run' : 'Run finished'}</h2>
        <p>{queue.length === 0 ? 'No approved test cases match the filters on this screen.' : `${recorded} result${recorded === 1 ? '' : 's'} saved on ${envName}. Dashboard and Release are updated.`}</p>
        <div className="run-mode-counts">
          {(['PASS', 'FAIL', 'BLOCKED', 'SKIPPED'] as RunStatus[]).map(status => <div key={status} className={cx('run-count', `tone-${status.toLowerCase()}`)}><b>{counts[status]}</b><span>{RESULT_LABEL[status]}</span></div>)}
        </div>
        <button className="primary-btn" onClick={() => onClose(counts)}>Back to test cases</button>
      </div>
    </div>
  }

  const steps = item.details?.steps || item.steps.map((action, stepIndex) => ({ number: stepIndex + 1, action, expected: item.expected_result }))
  const needsNote = pending !== null
  return <div className="run-mode-overlay" role="dialog" aria-modal="true" aria-label="Run mode">
    <div className="run-mode">
      <header className="run-mode-top">
        <div className="run-mode-title">
          <small>Run mode · {envName}</small>
          <b>Test {index + 1} of {queue.length}</b>
        </div>
        <div className="run-mode-progress" aria-hidden="true"><span style={{ width: `${(index / queue.length) * 100}%` }} /></div>
        <span className="run-mode-saved">{recorded} saved</span>
        <button type="button" className="icon-btn" aria-label="Exit run mode" title="Exit run mode (Esc)" onClick={() => onClose(counts)}><X size={18} /></button>
      </header>

      <div className="run-mode-body">
        <div className="run-mode-meta"><span className="tc-number">{caseLabel(item)}</span><span>{scenarioTypeLabel(item.scenario_type)}</span>{item.priority && <span>{item.priority}</span>}</div>
        <h3>{item.title}</h3>
        {item.details?.trace?.requirement_text && <p className="run-rule">{item.details.trace.requirement_text}</p>}
        <ol className="run-steps">
          {steps.map(step => <li key={step.number}><b>Step {step.number}</b><p>{step.action}</p>{step.expected && <small>Expected: {step.expected}</small>}</li>)}
        </ol>
        <p className="run-expected"><b>Final expected result:</b> {item.expected_result}</p>
        <label className={cx('run-note', needsNote && 'is-needed')}>
          Note {needsNote ? '(needed before saving)' : '(only needed for Failed or Blocked)'}
          <textarea ref={noteRef} rows={2} value={notes} onChange={event => setNotes(event.target.value)} placeholder="What you saw, or what blocked you" />
        </label>
        {error && <p className="run-error" role="alert">{error}</p>}
      </div>

      <footer className="run-mode-actions">
        <button type="button" className="result-btn tone-pass" disabled={busy} onClick={() => void record('PASS')}>Passed <kbd>P</kbd></button>
        <button type="button" className="result-btn tone-fail" disabled={busy} onClick={() => void record('FAIL')}>Failed <kbd>F</kbd></button>
        <button type="button" className="result-btn tone-blocked" disabled={busy} onClick={() => void record('BLOCKED')}>Blocked <kbd>B</kbd></button>
        <button type="button" className="result-btn tone-skipped" disabled={busy} onClick={() => void record('SKIPPED')}>Skipped <kbd>S</kbd></button>
        <div className="run-nav">
          <button type="button" className="secondary-btn" aria-label="Previous test case" disabled={index === 0} onClick={() => moveTo(index - 1)}><ChevronLeft size={16} /></button>
          <button type="button" className="secondary-btn" aria-label="Skip to next test case without recording" onClick={() => moveTo(index + 1)}><ChevronRight size={16} /></button>
        </div>
      </footer>
      <p className="run-keys">P passed · F failed · B blocked · S skipped · ← → move without saving · Esc exit · Ctrl+Enter save note</p>
    </div>
  </div>
}
