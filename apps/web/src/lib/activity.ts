import type { Audit, ExecutionProgress, FlowStatus, ProjectSummary } from './types'

const activityLabels: Record<string, string> = {
  'project.created': 'Project created',
  'project.reset': 'Project reset',
  'project.archived': 'Project archived',
  'source.imported': 'Document uploaded',
  'source.analysis.saved': 'Document review saved',
  'source.analysis.reviewed': 'Document review completed',
  'source.analysis.reopened': 'Document review reopened',
  'source.version.compared': 'New document version compared',
  'source.version.resolved': 'Version change decided',
  'qa.pipeline.ran': 'Run QA finished',
  'test_cases.generated': 'Test cases generated',
  'requirements.bulk_reviewed': 'Requirements decided',
  'test_cases.bulk_reviewed': 'Test cases decided',
  'quality.sample.drawn': 'Quality sample drawn',
  'quality.sample.reviewed': 'Quality sample reviewed',
  'credential.stored': 'Login saved securely',
  'scenario.run': 'End-to-end flow run',
  'scenario.suite_run': 'Multi-user flow run',
  'scenario.approved': 'End-to-end flow approved',
  'scenario.schedule_saved': 'Flow schedule changed',
  'scenario.hidden': 'Flow hidden',
  'scenario.shown': 'Flow shown again',
  'scenario.runs_hidden': 'Flow results hidden',
  'scenario.runs_shown': 'Flow results shown again',
  'test_case.flow_run': 'Test case run as a flow',
  'uat.imported': 'UAT results imported',
}

export const agentLabels: Record<string, string> = {
  requirement_agent: 'Requirement Analyst', test_design_agent: 'Test Designer', automation_agent: 'Automation Engineer',
  defect_agent: 'Defect Manager', quality_review_agent: 'Coverage Validator', review_agent: 'Reviewer', release_readiness_agent: 'Release Manager',
}

export function activityLabel(action: string) {
  if (activityLabels[action]) return activityLabels[action]
  const agent = /^agent\.(.+)\.run$/.exec(action)
  if (agent) return `${agentLabels[agent[1]] || agent[1].replaceAll('_', ' ')} ran`
  const text = action.replaceAll('.', ' ').replaceAll('_', ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export type ActivityKind = 'run' | 'document' | 'decision' | 'agent' | 'project'

export function activityKind(action: string): ActivityKind {
  if (action.startsWith('agent.')) return 'agent'
  if (action.startsWith('source.')) return 'document'
  if (action.startsWith('execution') || action.startsWith('qa.') || /^(scenario\.(run|suite_run)|test_case\.flow_run)$/.test(action)) return 'run'
  if (action.includes('reviewed') || action.includes('approved') || action.includes('rejected')) return 'decision'
  return 'project'
}

export type ActivityRow = { id: string; label: string; action: string; at: string; times: number; more: boolean }

/** Collapse repeated back-to-back events ("Reviewer ran" ×6) into one line. */
export function groupActivity(items: Audit[], limit: number): ActivityRow[] {
  const rows: ActivityRow[] = []
  for (const item of items) {
    const label = activityLabel(item.action)
    const last = rows[rows.length - 1]
    if (last && last.label === label) last.times += 1
    else rows.push({ id: item.id, label, action: item.action, at: item.created_at, times: 1, more: false })
  }
  if (items.length >= limit && rows.length) rows[rows.length - 1].more = true
  return rows
}

export function timeAgo(iso: string) {
  // The API stores UTC; some timestamps carry no zone suffix and would otherwise be read as local time.
  const diff = Date.now() - new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`).getTime()
  const minutes = Math.round(diff / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(hours / 24)
  return days === 1 ? 'yesterday' : `${days} days ago`
}

export type ReleaseTone = 'green' | 'amber' | 'red' | 'idle'

export function releaseState(summary: ProjectSummary, execution: ExecutionProgress, flows?: FlowStatus | null): { label: string; tone: ReleaseTone; detail: string; go: boolean } {
  const defects = execution.failed + execution.blocked
  const hasFlows = Boolean(flows && flows.approved > 0)
  if (summary.scenarios.approved === 0 && flows && hasFlows) {
    if (flows.failed) return { label: 'Not ready: flow failures', tone: 'red', detail: `${flows.failed} of ${flows.approved} end-to-end flow(s) failed or were blocked in their latest run.`, go: false }
    if (flows.not_verified) return { label: 'Not verified', tone: 'amber', detail: `${flows.not_verified} of ${flows.approved} end-to-end flow(s) have checks PIOS could not verify in their latest run.`, go: false }
    if (flows.not_run) return { label: 'Testing in progress', tone: 'amber', detail: `${flows.not_run} of ${flows.approved} approved end-to-end flow(s) not run yet.`, go: false }
    return { label: 'Ready – flows only', tone: 'green', detail: `All ${flows.approved} end-to-end flow(s) passed in their latest run. There are no approved test cases (no product document), so requirement coverage is not measured.`, go: true }
  }
  if (summary.scenarios.approved === 0) return { label: 'Not started', tone: 'idle', detail: 'Approve test cases, or approve and run an end-to-end flow.', go: false }
  if (summary.requirements.pending > 0) return { label: 'Needs decisions', tone: 'amber', detail: `${summary.requirements.pending} of ${summary.requirements.total} requirement(s) are pending review.`, go: false }
  if (defects > 0) return { label: 'Not ready: failures', tone: 'red', detail: `${defects} of ${execution.total} approved test case(s) failed or were blocked. Fix and retest them.`, go: false }
  if (flows?.failed) return { label: 'Not ready: flow failures', tone: 'red', detail: `${flows.failed} of ${flows.approved} end-to-end flow(s) failed or were blocked in their latest run.`, go: false }
  if (execution.not_verified > 0) return { label: 'Not verified', tone: 'amber', detail: `${execution.not_verified} of ${execution.total} run(s) have checks with no defined expected result. Define the expectation, then re-run.`, go: false }
  if (flows?.not_verified) return { label: 'Not verified', tone: 'amber', detail: `${flows.not_verified} of ${flows.approved} end-to-end flow(s) have checks PIOS could not verify in their latest run.`, go: false }
  if (execution.not_run > 0) return { label: 'Testing in progress', tone: 'amber', detail: `${execution.not_run} of ${execution.total} approved test case(s) not run yet.`, go: false }
  if (execution.skipped > 0) return { label: 'Ready – with conditions', tone: 'green', detail: `${execution.skipped} of ${execution.total} approved test case(s) were skipped. Every other one passed.`, go: true }
  return { label: 'Ready for release', tone: 'green', detail: 'Every approved test case has a passing run.', go: true }
}
