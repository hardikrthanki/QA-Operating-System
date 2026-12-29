import { AlertTriangle, Check, Download, RefreshCw, Sparkles, X } from 'lucide-react'
import type { ValidationReport } from '../lib/types'
import { cx } from '../lib/ui'

export function UploadCheckPanel({ report, busy, onRecheck }: { report: ValidationReport | null; busy?: boolean; onRecheck?: () => void }) {
  const checks = report?.checks || []
  if (!checks.length) return null
  const failed = checks.filter(item => item.status === 'fail').length
  const warned = checks.filter(item => item.status === 'warn').length
  const passed = checks.length - failed - warned
  return <details className="panel upload-check" open={failed > 0}>
    <summary>
      <span className={cx('status-badge', failed ? 'danger' : warned ? 'warning' : 'success')}>{failed ? 'Problems' : warned ? 'Warnings' : 'Passed'}</span>
      <b>Upload check</b>
      <small>{passed} passed · {warned} warnings · {failed} problems</small>
    </summary>
    <p className="upload-check-intro">After every upload, PIOS re-reads the stored file and checks each step: the file itself, the extracted requirements, the review tabs, and the generated test cases.</p>
    <ol className="upload-check-list">{checks.map(item => <li key={item.key} className={item.status}>
      <span className="upload-check-icon">{item.status === 'pass' ? <Check size={13} /> : item.status === 'warn' ? <AlertTriangle size={13} /> : <X size={13} />}</span>
      <div><b>{item.label}</b><p>{item.detail}</p>{item.examples.length > 0 && <ul>{item.examples.map(example => <li key={example}>{example}</li>)}</ul>}</div>
    </li>)}</ol>
    {onRecheck && <div className="editor-actions upload-check-actions"><button className="secondary-btn" title="Re-read the stored document and run every check again." onClick={onRecheck} disabled={busy}><RefreshCw size={14} />Re-check document</button></div>}
  </details>
}

export function ValidationPanel({ report, busy, onRecheck, onExport, onRun }: {
  report: ValidationReport | null
  busy?: boolean
  onRecheck?: () => void
  onExport?: () => void
  onRun?: () => void
}) {
  if (!report) return <section className="panel loading-panel"><div className="loading-bar" /><h3>Checking data consistency</h3><p>Confirming that requirements and test cases still match the uploaded document.</p></section>
  return <section className="panel validation-panel compact-validation">
    <div className="validation-strip">
      <div>
        <span className={cx('status-badge', report.ready_for_export ? 'success' : 'warning')}>{report.ready_for_export ? 'Ready to export' : 'Needs review'}</span>
        <b>{report.requirements.approved} approved requirements · {report.scenarios.approved} approved cases</b>
        <small>{report.issues.length ? report.issues[0].message : 'Generated data still matches the uploaded document'}</small>
      </div>
      <div className="editor-actions">
        {onRun && <button className="secondary-btn" title="Sort waiting lines and write draft test cases for approved rules. It never approves anything." onClick={onRun} disabled={busy}><Sparkles size={14} />Run QA</button>}
        {onRecheck && <button className="secondary-btn" title="Check again that requirements and test cases still match the uploaded document." onClick={onRecheck} disabled={busy}><RefreshCw size={14} />Re-check</button>}
        {onExport && <button className="secondary-btn" title="Download one Excel sheet with approved test cases, numbered steps, preconditions, and test data." onClick={onExport} disabled={busy}><Download size={14} />Export</button>}
      </div>
    </div>
    {report.issues.length ? <details><summary>See validation details</summary><div className="validation-issues">{report.issues.map(issue => <div className={cx('validation-issue', issue.severity)} key={`${issue.area}-${issue.message}`}><AlertTriangle size={14} /><div><b>{issue.area}</b><p>{issue.message}</p></div></div>)}</div></details> : <div className="empty-inline"><Check size={16} />No validation issues found.</div>}
  </section>
}
