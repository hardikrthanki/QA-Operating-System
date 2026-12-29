/** Set by Explore when it creates a starter draft; End-to-End Flows opens that draft on arrival. */
export const OPEN_PLAN_KEY = 'pios.flows.openPlan'

export type DataCheck = { field: string; op: string; value?: unknown; base?: string | null }

export type PlanAction = {
  type: string
  target?: string | null
  label?: string | null
  value?: string | null
  ms?: number | null
  path?: string | null
  save?: Record<string, string>
  checks?: DataCheck[]
  pattern?: string | null
  save_as?: string | null
  match?: 'contains' | 'equals' | null
}

export type PlanStep = {
  name: string
  path: string
  purpose: string
  modules: string[]
  writes_data: boolean
  actions: PlanAction[]
  expect_text: string[]
  forbid_text: string[]
}

export type Expectation = {
  id: string
  step: string
  kind: 'screen_text' | 'screen_hidden'
  text: string
  statement: string
  source: 'user' | 'agent_suggested'
  source_ref: string
  status: string
}

export type PlanSummary = {
  id: string
  title: string
  source: string
  status: 'draft' | 'approved'
  created_at?: string
  login_role?: string | null
  demo_account?: string | null
  mode?: 'read_only' | 'full'
  steps: number
  expectations: number
  open_items: string[]
  writes_data: boolean
  fingerprint: string
  test_case_id?: string | null
  invalid?: string
  hidden?: boolean
  last_run?: { run_id: string; result: string; finished_at?: string } | null
}

export type Grounding = { matched: string[]; notes: string[]; screens_known: number }

export type PlanDetail = PlanSummary & {
  text: string | null
  text_note: string | null
  grounding?: Grounding | null
  repaired_from?: string | null
  plan: {
    title: string
    business_flow: string
    mode: 'read_only' | 'full'
    login_role: string | null
    demo_account: string | null
    inputs: Record<string, unknown>
    steps: PlanStep[]
    expectations: Expectation[]
    clarifications: string[]
    data_changes: string[]
  }
}

export type CheckResult = {
  label: string
  result: string
  expected?: unknown
  actual?: unknown
  detail?: string
  rule?: string
  formula?: string
  source?: string
  tolerance?: number
  /** Requests PIOS blocked on this screen that nobody has classified yet ("POST /path"). */
  blocked?: string[]
}

export type StepResult = {
  index: number
  name: string
  path: string
  status: string
  error?: string | null
  duration_ms?: number
  modules?: string[]
  expectation_source?: string | null
  checks: CheckResult[]
}

export type Finding = {
  kind: 'observed' | 'suggestion'
  impact: 'high' | 'medium' | 'low'
  title: string
  evidence: string
  steps: number[]
  improvement: string
  benefit: string
  confidence: string
  caution?: string | null
}

export type Usability = {
  summary: { actions: number; screens: number; page_changes: number; duration_ms: number; wait_ms: number; steps_not_run: number; observed: number; suggestions: number }
  journey: Array<{ index: number; name: string; path: string; status: string; duration_ms?: number | null; actions: number; friction: boolean }>
  findings: Finding[]
  boundaries: string[]
}

export type ShotItem = { label: string; file: string; failed_screen?: boolean }

export type Repair = { step: string; kind: 'button' | 'field'; missing: string; replacement: string | null; available: string[] }

export type SinceLastRun = {
  previous_run_id?: string
  previous_finished_at?: string
  previous_result?: string
  result_changed: boolean
  same_version: boolean
  changed_checks: Array<{ check: string; before: string; after: string }>
  new_checks: number
  duration_ms?: number | null
  previous_duration_ms?: number | null
  duration_change_ms?: number | null
}

export type FlowRun = {
  plan_id?: string
  plan_title?: string
  login_role?: string | null
  demo_account?: string | null
  saved_sign_in?: boolean
  result: string
  screenshots?: ShotItem[]
  steps?: StepResult[]
  usability?: Usability
  repairs?: Repair[]
  since_last_run?: SinceLastRun | null
  test_case_id?: string | null
  execution_id?: string | null
  safety?: RunSafety
  log?: string
}

export type RunSafety = {
  environment: string
  base_url: string | null
  allowlisted: boolean
  not_production: boolean
  sandbox: boolean
  plan_saves_data: boolean
  network: {
    sign_in_writes: number
    allowed_writes: number
    allowed_write_urls: string[]
    blocked_writes: number
    blocked_unmarked: number
    blocked_offsite: number
    blocked_write_urls?: string[]
    read_posts?: number
    read_post_urls?: string[]
    ignored_posts?: number
  } | null
}

export type ScreenInfo = {
  path: string
  name: string
  module?: string | null
  buttons: string[]
  fields: Array<{ label: string; options?: string[] | null }>
  seen_at: string
}

export type CaseInfo = { id: string; title: string; expected_result: string; steps: string[]; requirement_id?: string | null; has_live_plan: boolean }

export type FlowContext = {
  screens: ScreenInfo[]
  explored_at: string | null
  test_cases: CaseInfo[]
  requirements: Array<{ id: string; text: string; test_case_ids: string[] }>
  rules: Array<{ name: string; description: string; has_source: boolean }>
}

export type Recording = {
  id: string
  status: 'recording' | 'recorded' | 'empty' | 'blocked'
  message?: string
  notes?: string[]
  plan_id?: string
}

export type FlowSchedule = {
  enabled: boolean
  environment_id: string | null
  plan_ids: string[]
  every_hours: number
  review_usability: boolean
  last_run_at?: string | null
  last_result?: string | null
  last_error?: string | null
  next_run_at?: string | null
}

export type RunReport = FlowRun & {
  run_id: string
  kind?: 'suite'
  environment: string
  shared_record_name?: string
  ended: string
  detail?: string
  finished_at?: string
  plans_requested?: number
  plans_completed?: number
  trigger?: 'person' | 'schedule'
  hidden?: boolean
  runs?: Array<FlowRun & { index: number }>
}

export type CalcRule = { name: string; formula: string; source: string; tolerance: number; description?: string }

export const STEP_SYNTAX: Array<[string, string]> = [
  ['Open /orders as Orders', 'start a step on a screen'],
  ['Module: Orders', 'the business area this step touches'],
  ['Writes: places one QA-TEST order', 'this step may save data (you confirm it before running)'],
  ['Click Place order · Fill Quantity = 50 · Select Side = BUY', 'what to do on the screen'],
  ['Expect Order placed · Forbid Error', 'text that must / must not show'],
  ['API /api/orders?reference={{record_name}} check items.0.quantity equals 50', 'check saved data'],
  ['API /api/positions save qty_before = totalQuantity', 'remember a value for later'],
  ['Capture pnl after Net P&L:', 'read a number from the screen'],
  ['Compare qty_after increased by 50 from qty_before', 'compare remembered values'],
  ['Compare pnl matches rule net_pnl', 'check against a calculation rule'],
  ['Question: Which portfolio?', 'an open question; blocks approval until removed'],
]

export function showValue(value: unknown): string {
  if (value === undefined || value === null) return '—'
  return typeof value === 'string' ? value : JSON.stringify(value)
}

export function seconds(ms?: number | null): string {
  if (ms === undefined || ms === null) return '—'
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.floor(ms / 60000)}m ${Math.round((ms % 60000) / 1000)}s`
}

export function describeAction(action: PlanAction): string {
  const check = (c: DataCheck) => `${c.field} ${c.op.replace(/_/g, ' ')}${c.value !== undefined && c.value !== null ? ` ${showValue(c.value)}` : ''}${c.base ? ` from ${c.base}` : ''}`
  switch (action.type) {
    case 'click': return `Click "${action.target}"`
    case 'fill': return `Type "${action.value}" into ${action.label}`
    case 'select': return `Choose "${action.value}" in ${action.label}`
    case 'wait': return `Wait ${action.ms} ms`
    case 'capture_text': return `Read ${action.save_as} from the screen`
    case 'api_check': {
      const saves = Object.entries(action.save || {}).map(([name, field]) => `${name} = ${field}`).join(', ')
      const checks = (action.checks || []).map(check).join('; ')
      return `Read ${action.path}${saves ? ` and remember ${saves}` : ''}${checks ? ` and check ${checks}` : ''}`
    }
    case 'compare': return `Check ${(action.checks || []).map(check).join('; ')}`
    case 'rows_check': return `Check every row's ${action.label} ${action.match === 'equals' ? 'is' : 'contains'} "${action.value}"`
    case 'count_rows': return `Count the list's entries as ${action.save_as}`
    default: return action.type.replace(/_/g, ' ')
  }
}

/** Inserts step lines at the end of one step's block (blocks start at "Open /..." lines). */
export function insertIntoStep(text: string, stepIndex: number, newLines: string[]): string {
  const lines = text.split('\n')
  const starts = lines.map((line, i) => (/^\s*(\d+[.)-]\s*)?(open|go to|visit|navigate to)\s+\//i.test(line) ? i : -1)).filter(i => i >= 0)
  const start = starts[stepIndex]
  if (start === undefined) return `${text.trimEnd()}\n${newLines.join('\n')}`
  let end = starts[stepIndex + 1] ?? lines.length
  const question = lines.findIndex((line, i) => i > start && i < end && /^\s*question:/i.test(line))
  if (question >= 0) end = question
  while (end > start + 1 && lines[end - 1].trim() === '') end -= 1
  return [...lines.slice(0, end), ...newLines, ...lines.slice(end)].join('\n')
}

export function valueName(text: string): string {
  const name = text.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+/, '').replace(/_+$/, '').slice(0, 30)
  return name || 'value'
}
