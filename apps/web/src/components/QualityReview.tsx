import { CheckCircle2, Dices, ShieldCheck, Sparkles, XCircle } from 'lucide-react'
import { request } from '../lib/api'
import type { Project, QualityReport, QualitySample, TestCase } from '../lib/types'
import { cx, isSecurityType, scenarioTypeLabel, shortCaseId } from '../lib/ui'
import { ClampText } from './Scan'

const severityLabel = { high: 'High', medium: 'Medium', low: 'Low' } as const

export function QualityBadge({ score, grade }: { score?: number; grade?: string }) {
  if (score === undefined || !grade) return null
  return <span className={cx('q-badge', `q-${grade}`)} title={`Quality score ${score} of 100 (${grade}).`}>{score}</span>
}

export function QualityReview({ active, report, cases, caseLabel, mutate, refresh, onOpenCase, onIssueFilter }: {
  active: Project
  report: QualityReport | null
  cases: TestCase[]
  caseLabel: (item: TestCase) => string
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  refresh: () => Promise<void>
  onOpenCase: (id: string) => void
  onIssueFilter: (code: string) => void
}) {
  if (!report) return <div className="panel empty-inline">Checking the quality of every generated test case…</div>
  const { summary, coverage, sample } = report
  const caseMap = new Map(cases.map(item => [item.id, item]))
  const scoreMap = new Map(report.cases.map(item => [item.id, item]))
  const functional = coverage.types.filter(row => !isSecurityType(row.type))
  const security = coverage.types.filter(row => isSecurityType(row.type))
  const missingTotal = coverage.types.reduce((sum, row) => sum + row.missing, 0)

  async function generateMissing() {
    await mutate(() => request<{ created: number }>(`/projects/${active.id}/requirements/generate-test-cases`, { method: 'POST' }), 'Missing test cases were generated for approved requirements.', refresh)
  }
  async function drawSample() {
    await mutate(() => request<QualitySample>(`/projects/${active.id}/quality/sample`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }), 'A new random review sample was drawn.', refresh)
  }
  async function verdict(caseId: string, value: 'good' | 'needs_fix' | 'clear') {
    await mutate(() => request<QualitySample>(`/projects/${active.id}/quality/sample/${caseId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ verdict: value }) }), value === 'good' ? 'Marked as looks right.' : value === 'needs_fix' ? 'Marked as needs a fix.' : 'Verdict cleared.', refresh)
  }

  return <div className="quality-review">
    <section className="panel">
      <div className="panel-heading"><div><h3>Is the generated output right?</h3><p>PIOS checks every active test case against fixed rules: specific steps, an expected result for each step, measurable outcomes, a link back to the document, and no copies of another case.</p></div></div>
      <div className="kpi-grid q-kpis">
        <div className="kpi-card"><span>Average score</span><b>{summary.average_score}</b><small>of 100 across {summary.cases} cases</small></div>
        <div className="kpi-card tone-good"><span>Good</span><b>{summary.good}</b><small>score 85 or more</small></div>
        <div className="kpi-card tone-warn"><span>Fair</span><b>{summary.fair}</b><small>score 60–84</small></div>
        <div className="kpi-card tone-bad"><span>Poor</span><b>{summary.poor}</b><small>under 60: fix before running</small></div>
      </div>
      {report.issues.length ? <div className="dash-table-wrap"><table className="dash-table compact q-issues">
        <thead><tr><th>Problem found</th><th>Severity</th><th className="num">Cases</th><th /></tr></thead>
        <tbody>{report.issues.map(issue => <tr key={issue.code}>
          <td>{issue.label}</td>
          <td><span className={cx('status-badge', issue.severity === 'high' ? 'danger' : issue.severity === 'medium' ? 'warning' : 'muted')}>{severityLabel[issue.severity]}</span></td>
          <td className="num">{issue.count}</td>
          <td className="num"><button className="link-btn" title="List the test cases with this problem." onClick={() => onIssueFilter(issue.code)}>Show cases</button></td>
        </tr>)}</tbody>
      </table></div> : <div className="empty-inline">No problems found in the generated test cases.</div>}
    </section>

    <section className="panel">
      <div className="panel-heading">
        <div><h3>Coverage matrix</h3><p>{coverage.complete} of {coverage.approved_requirements} approved requirements have every testing type that applies to them. {missingTotal ? `${missingTotal} test cases are still missing.` : 'Nothing is missing.'}</p></div>
        {missingTotal > 0 && <button className="primary-btn push-right" title="Create the missing test cases for approved requirements." onClick={generateMissing}><Sparkles size={14} />Generate missing</button>}
      </div>
      <CoverageTable title="Functional and non-functional" rows={functional} />
      <CoverageTable title="Security (OWASP Top 10)" rows={security} icon />
      {coverage.gaps.length > 0 && <details className="q-gaps"><summary>{coverage.with_gaps} requirements with missing types</summary>
        <ul className="dash-list">{coverage.gaps.slice(0, 40).map(gap => <li key={gap.requirement_id}><div><ClampText text={gap.rule_text} /><small>{gap.page_ref || 'No reference'}</small></div><div className="q-missing">{gap.missing.map(type => <span key={type} className={`tiny-tag type-tag type-${type}`}>{scenarioTypeLabel(type)}</span>)}</div></li>)}</ul>
      </details>}
    </section>

    <section className="panel">
      <div className="panel-heading">
        <div><h3>Sample review</h3><p>Rules cannot judge meaning. Read a random sample by hand: if at least 9 out of 10 look right, the rest can be bulk-approved with confidence.</p></div>
        <button className="secondary-btn push-right" title="Pick a new random 10% sample (5 to 25 cases)." onClick={drawSample}><Dices size={14} />{sample ? 'Draw a new sample' : 'Draw a sample'}</button>
      </div>
      {sample ? <>
        <div className="q-sample-summary">
          <span><b>{sample.reviewed}</b> of {sample.case_ids.length} reviewed</span>
          <span className="t-good"><b>{sample.good}</b> look right</span>
          <span className="t-bad"><b>{sample.needs_fix}</b> need a fix</span>
          <span>Pass rate <b>{sample.pass_rate === null ? '—' : `${sample.pass_rate}%`}</b></span>
          <span className="muted-note">Drawn from {sample.pool_size} {sample.pool} cases</span>
        </div>
        <p className={cx('q-advice', sample.reviewed === sample.case_ids.length && (sample.pass_rate ?? 0) >= 90 ? 'ok' : sample.reviewed === sample.case_ids.length ? 'bad' : '')}>{sample.advice}</p>
        <ol className="q-sample">{sample.case_ids.map(id => {
          const item = caseMap.get(id)
          const score = scoreMap.get(id)
          const current = sample.verdicts[id]?.verdict
          if (!item) return null
          return <li key={id} className={cx(current && `v-${current}`)}>
            <button type="button" className="q-sample-open" title="Open this test case to read its steps." onClick={() => onOpenCase(id)}>
              <span className="tc-number">{caseLabel(item)}</span>
              <span className="tc-main"><b className="short-id">{shortCaseId(item.display_id, item.title)}</b><small><span className={`type-dot type-${item.scenario_type}`} />{scenarioTypeLabel(item.scenario_type)}</small></span>
              <QualityBadge score={score?.score} grade={score?.grade} />
            </button>
            <div className="q-verdict">
              <button className={cx('secondary-btn', current === 'good' && 'selected')} title="The steps and expected results match the requirement." onClick={() => verdict(id, current === 'good' ? 'clear' : 'good')}><CheckCircle2 size={14} />Looks right</button>
              <button className={cx('secondary-btn', current === 'needs_fix' && 'selected danger')} title="Something is wrong or missing in this case." onClick={() => verdict(id, current === 'needs_fix' ? 'clear' : 'needs_fix')}><XCircle size={14} />Needs fix</button>
            </div>
          </li>
        })}</ol>
      </> : <div className="empty-inline">No sample yet. Draw one to check the generated cases by hand.</div>}
    </section>
  </div>
}

function CoverageTable({ title, rows, icon }: { title: string; rows: QualityReport['coverage']['types']; icon?: boolean }) {
  if (!rows.length) return null
  return <div className="q-coverage dash-table-wrap">
    <h4>{icon && <ShieldCheck size={14} />}{title}</h4>
    <table className="dash-table compact">
      <thead><tr><th>Testing type</th>{icon && <th>OWASP category</th>}<th className="num">Applies to</th><th className="num">Approved</th><th className="num">Pending</th><th className="num">Missing</th><th>Coverage</th></tr></thead>
      <tbody>{rows.map(row => {
        const pct = row.applicable ? Math.round(((row.approved + row.pending) / row.applicable) * 100) : 0
        return <tr key={row.type}>
          <td><span className={`type-dot type-${row.type}`} />{scenarioTypeLabel(row.type)}</td>
          {icon && <td className="muted-cell">{row.owasp}</td>}
          <td className="num">{row.applicable}</td>
          <td className="num">{row.approved}</td>
          <td className="num">{row.pending}</td>
          <td className={cx('num', row.missing > 0 && 't-bad')}>{row.missing}</td>
          <td><div className="q-bar" title={`${pct}% have a test case`}><span className="seg-pass" style={{ width: `${row.applicable ? (row.approved / row.applicable) * 100 : 0}%` }} /><span className="seg-pending" style={{ width: `${row.applicable ? (row.pending / row.applicable) * 100 : 0}%` }} /></div></td>
        </tr>
      })}</tbody>
    </table>
  </div>
}
