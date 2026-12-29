import type { Screen } from '../components/Shell'
import type { ProjectSummary } from './types'

export type StepKey = 'review' | 'requirements' | 'scenarios' | 'cases'
export type StepState = 'done' | 'todo' | 'waiting'
/** `short` is the few words shown under the step name in the sidebar. */
export type StepInfo = { screen: StepKey; label: string; state: StepState; count: number; detail: string; short: string }

export const stepOrder: StepKey[] = ['review', 'requirements', 'scenarios', 'cases']
export const stepLabels: Record<StepKey, string> = { review: 'Document', requirements: 'Requirements', scenarios: 'Test design', cases: 'Run Tests' }
export type NextAction = { screen: Screen; title: string; detail: string; action: string; runQa?: boolean }
export type StepProgress = { done: number; total: number; label: string }

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

export function stepInfo(summary: ProjectSummary | null): Record<StepKey, StepInfo> {
  const hasSource = Boolean(summary?.source_file)
  const req = summary?.requirements ?? { total: 0, pending: 0, approved: 0, rejected: 0 }
  const scen = summary?.scenarios ?? { approved: 0, pending: 0, total: 0 }
  const exec = summary?.execution ?? { total: 0, passed: 0, failed: 0, blocked: 0, skipped: 0, not_verified: 0, not_run: 0 }
  const qa = summary?.qa
  const openFindings = (summary?.open_questions ?? 0) + (summary?.open_gaps ?? 0)
  const withoutCases = qa?.approved_without_cases ?? 0
  const failures = exec.failed + exec.blocked

  const step = (screen: StepKey, state: StepState, short: string, detail: string, count = 0): StepInfo =>
    ({ screen, label: stepLabels[screen], state, count, detail, short })

  const review = !hasSource
    ? step('review', 'todo', 'Upload needed', 'Upload the product document')
    : summary?.analysis_status === 'reviewed'
      ? step('review', 'done', 'Review complete', 'Review complete')
      : step('review', 'todo', openFindings ? `${openFindings} open items` : 'Mark as complete', openFindings ? `${plural(summary?.open_questions ?? 0, 'question')} and ${plural(summary?.open_gaps ?? 0, 'gap')} open` : 'Read it and mark complete', openFindings)

  const requirements = !hasSource
    ? step('requirements', 'waiting', 'After upload', 'Starts after the document is uploaded')
    : req.pending > 0
      ? step('requirements', 'todo', `${req.pending} of ${req.total} pending`, `${req.pending} of ${req.total} pending review · ${req.approved} approved`, req.pending)
      : req.approved > 0
        ? step('requirements', 'done', `${req.approved} approved`, `${req.approved} approved`)
        : step('requirements', 'waiting', 'None found', 'No requirements found yet')

  const scenarios = req.approved === 0
    ? step('scenarios', 'waiting', 'After requirements', 'Approve requirements first')
    : scen.pending > 0
      ? step('scenarios', 'todo', `${scen.pending} to review`, `${scen.pending} draft test cases to review · ${scen.approved} approved`, scen.pending)
      : withoutCases > 0
        ? step('scenarios', 'todo', 'Run QA needed', `${plural(withoutCases, 'approved requirement')} without test cases`, withoutCases)
        : scen.approved > 0
          ? step('scenarios', 'done', `${scen.approved} approved`, `${scen.approved} test cases approved`)
          : step('scenarios', 'waiting', 'Run QA to start', 'Run QA to write draft test cases')

  const cases = scen.approved === 0
    ? step('cases', 'waiting', 'After test design', 'Approve test cases on Test design first')
    : exec.not_run > 0
      ? step('cases', 'todo', `${exec.not_run} to run`, `${plural(exec.not_run, 'test case')} not run yet`, exec.not_run)
      : failures > 0
        ? step('cases', 'todo', `${failures} to retest`, `${failures} of ${exec.total} failed or blocked`, failures)
        : exec.not_verified > 0
          ? step('cases', 'todo', `${exec.not_verified} not verified`, `${exec.not_verified} of ${exec.total} have checks with no expected result`, exec.not_verified)
          : step('cases', 'done', 'All passed', 'All run and passed')

  return { review, requirements, scenarios, cases }
}

/** The step the user should work on now, or null when everything is done. */
export function focusStep(summary: ProjectSummary | null): StepKey | null {
  if (!summary) return null
  const next = globalNext(summary)
  const key = next.screen as StepKey
  if (!stepOrder.includes(key)) return null
  return stepInfo(summary)[key].state === 'done' ? null : key
}

/** Percent of the step that is finished, or null when there is nothing to measure yet. */
export function stepPercent(summary: ProjectSummary | null, key: StepKey): number | null {
  if (!summary) return null
  if (key === 'review') return summary.source_file ? (summary.analysis_status === 'reviewed' ? 100 : null) : null
  const progress = stepProgress(summary, key)
  return progress ? Math.round((progress.done / progress.total) * 100) : null
}

/** The single most useful thing to do next, across the whole project. */
export function globalNext(summary: ProjectSummary | null): NextAction {
  if (!summary?.source_file) return { screen: 'review', title: 'Upload the product document', detail: 'PIOS reads it on this computer and turns it into requirements you can approve.', action: 'Go to Document' }
  const qa = summary.qa
  const withoutCases = qa?.approved_without_cases ?? 0
  if (withoutCases > 0) return { screen: 'scenarios', title: `Write test cases for ${plural(withoutCases, 'approved requirement')}`, detail: 'Run QA writes draft test cases for them. Nothing is approved for you: they wait for your review.', action: 'Run QA', runQa: true }
  if (summary.requirements.pending > 0) return { screen: 'requirements', title: `Decide ${plural(summary.requirements.pending, 'requirement')}`, detail: requirementHint(summary), action: 'Open Requirements' }
  if (summary.scenarios.pending > 0) return { screen: 'scenarios', title: `Review ${plural(summary.scenarios.pending, 'draft test case')}`, detail: 'Approve or reject each draft. Approved test cases move to Run Tests.', action: 'Open Test design' }
  if (summary.analysis_status !== 'reviewed') return { screen: 'review', title: 'Finish the document review', detail: `${plural(summary.open_questions, 'open question')} and ${plural(summary.open_gaps, 'gap')} are still open. Settle them, then click Mark complete to unlock Requirements.`, action: 'Open Document' }
  if (summary.execution.not_run > 0) return { screen: 'cases', title: `Record results for ${plural(summary.execution.not_run, 'test case')}`, detail: 'Run in Run mode, by hand, or with an approved Playwright script. Saved results update Dashboard and Release.', action: 'Open Run Tests' }
  const failures = summary.execution.failed + summary.execution.blocked
  if (failures > 0) return { screen: 'cases', title: `Retest ${plural(failures, 'failed or blocked case')}`, detail: 'After the fix, run them again and record the new result to clear Release blockers.', action: 'Open Run Tests' }
  const notVerified = summary.execution.not_verified
  if (notVerified > 0) return { screen: 'cases', title: `Define expected results for ${plural(notVerified, 'not verified run')}`, detail: 'Those runs had checks with no defined expected result, so they are not counted as passed. Add the rule to the project profile, then re-run.', action: 'Open Run Tests' }
  return { screen: 'cases', title: 'Everything is reviewed and tested', detail: 'Export the Excel workbook, or check Release readiness.', action: 'Open Run Tests' }
}

export function requirementHint(summary: ProjectSummary): string {
  const qa = summary.qa
  const parts: string[] = []
  if (qa?.clear_pending) parts.push(`${qa.clear_pending} look clear and can be approved in one click`)
  if (qa?.labels_pending) parts.push(`${qa.labels_pending} are headings, not rules`)
  if (qa?.review_count) parts.push(`${qa.review_count} need a closer read`)
  return parts.length ? `${parts.join(' · ')}.` : 'Approve the lines that are real rules and reject the rest.'
}

/** What to do on this screen, or null when this screen has nothing left to do. */
export function localNext(summary: ProjectSummary | null, screen: Screen): { title: string; detail: string } | null {
  if (!summary) return null
  if (screen === 'review') {
    if (!summary.source_file) return { title: 'Upload the product document', detail: 'Choose the file below. PIOS reads it on this computer and prepares the review.' }
    if (summary.analysis_status !== 'reviewed') return { title: 'Read the findings, then mark the review complete', detail: `${plural(summary.open_questions, 'open question')} and ${plural(summary.open_gaps, 'gap')} are open. Resolve each one or add it to requirements, then click Mark complete.` }
    return null
  }
  if (screen === 'requirements' && summary.requirements.pending > 0) return { title: `Decide ${plural(summary.requirements.pending, 'requirement')}`, detail: `${requirementHint(summary)} Approved rules unlock draft test cases.` }
  if (screen === 'scenarios' && summary.scenarios.pending > 0) return { title: `Review ${plural(summary.scenarios.pending, 'draft test case')}`, detail: 'Approve or reject each draft. Approved test cases move to Run Tests.' }
  if (screen === 'cases' && summary.scenarios.approved > 0) {
    const exec = summary.execution
    if (exec.not_run > 0) return { title: `Record results for ${plural(exec.not_run, 'test case')}`, detail: 'Use Run mode, manual steps, or Run automated. Saved results update Dashboard and Release.' }
    if (exec.failed + exec.blocked > 0) return { title: `Retest ${plural(exec.failed + exec.blocked, 'failed or blocked case')}`, detail: 'Choose "Failed or blocked" in the list, run each one again after the fix, and save the new result.' }
    if (exec.not_verified > 0) return { title: `Define expected results for ${plural(exec.not_verified, 'not verified run')}`, detail: 'Choose "Not verified" in the list. Each run log names the check that had no expected result; add that rule to the project profile, then re-run.' }
  }
  return null
}

export function stepProgress(summary: ProjectSummary | null, screen: Screen): StepProgress | null {
  if (!summary) return null
  const req = summary.requirements
  if (screen === 'requirements' && req.total > 0) return { done: req.approved + req.rejected, total: req.total, label: 'requirements decided' }
  if (screen === 'scenarios' && summary.scenarios.total > 0) return { done: summary.scenarios.total - summary.scenarios.pending, total: summary.scenarios.total, label: 'draft test cases reviewed' }
  if (screen === 'cases' && summary.execution.total > 0) return { done: summary.execution.total - summary.execution.not_run, total: summary.execution.total, label: 'approved test cases run' }
  return null
}
