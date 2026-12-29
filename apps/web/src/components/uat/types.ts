export type UatResult = 'pass' | 'fail' | 'improve' | 'info' | 'blocked'
export type UatCoverageState = 'done' | 'partial' | 'not_run'
export type UatCounts = Record<UatResult, number>

export type UatRound = {
  id: string; round_key: string; title: string; tested_on: string; environment: string
  imported_at: string | null; screenshots: number; total: number
  results: UatCounts
  bugs: Record<'critical' | 'high' | 'medium' | 'low' | 'unrated', number>
  coverage: Record<UatCoverageState | 'total', number>
  findings: { bugs: number; improvements: number; observations: number; questions: number }
  modules: Array<UatCounts & { module: string; total: number }>
}

export type UatCase = {
  id: string; ref: string; module: string; title: string; result: UatResult; severity: string | null
  type: string; role: string; expected: string; actual: string; suggestion: string
  steps: string[]; screenshots: string[]
}

export type UatDetail = {
  round: UatRound
  decisions: Record<string, string>
  results: {
    title: string; tested_on: string; environment: string; scope: string; basis: string; summary: string
    urgent: string[]; cases: UatCase[]
    coverage: Array<{ module: string; step: string; action: string; state: UatCoverageState; note: string }>
    improvements: string[]; observations: string[]; questions: string[]; remaining: string[]; notes: string[]
    records: Array<{ module: string; name: string }>
  }
}

export const RESULT_LABELS: Record<UatResult, string> = {
  pass: 'Passed', fail: 'Failed', improve: 'Can improve', info: 'Observation', blocked: 'Blocked',
}
export const RESULT_TONES: Record<UatResult, string> = { pass: 'success', fail: 'danger', improve: 'warning', info: 'muted', blocked: 'warning' }
export const COVERAGE_LABELS: Record<UatCoverageState, string> = { done: 'Done', partial: 'Partly checked', not_run: 'Not run' }

export function bugLine(round: UatRound) {
  const names: Array<[keyof UatRound['bugs'], string]> = [['critical', 'critical'], ['high', 'high'], ['medium', 'medium'], ['low', 'low'], ['unrated', 'not rated']]
  return names.filter(([key]) => round.bugs[key] > 0 || ['high', 'medium', 'low'].includes(key)).map(([key, label]) => `${round.bugs[key]} ${label}`).join(' · ')
}

/** Filter handed from the Dashboard card to the UAT Results screen. */
export type UatFilter = { round: string; module?: string; result?: UatResult; coverage?: boolean }
let pending: UatFilter | null = null
export function openUatWith(filter: UatFilter | null) { pending = filter }
export function uatFilter() { return pending }
