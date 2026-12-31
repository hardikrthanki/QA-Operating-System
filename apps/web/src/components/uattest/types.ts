import { request } from '../../lib/api'
import type { UatCoverageState, UatResult } from '../uat/types'

export type RoleKind = 'credential' | 'demo' | 'session' | 'none'
export type TestRole = { name: string; kind: RoleKind; account: string }
export type Template = { id: string; label: string; type: string; steps: string; review: boolean }
export type Setup = { roles: TestRole[]; credentials: string[]; demo_sign_in_button: string | null; uploads: string[]; templates: Template[]; types: string[] }
export type Severity = 'critical' | 'high' | 'medium' | 'low'
export type WriteException = { method: 'POST' | 'PUT' | 'PATCH'; path: string; role: string; reason: string }

export type CheckInput = {
  title: string; module: string; role: string; type: string; expected: string; steps: string
  review: boolean; depends_on: string; workflow_module: string; workflow_step: string
  linked_creates: boolean; write_exceptions: WriteException[]; group: string; access: '' | 'allowed' | 'denied'
  source_key: string; covers: string[]
}
export type CheckDef = CheckInput & { writes_data: boolean; data_changes: string[]; automatic: boolean; roles_used: string[]; questions: string[]; generated?: string }
export type Review = { result?: UatResult | null; severity?: Severity | null; actual?: string; suggestion?: string; by?: string | null }
export type Capture = { text: string; buttons: string[]; fields: string[]; messages: string[]; menu: string[]; failed_reads?: string[] }
export type RunStep = {
  index: number; name: string; path: string; status: string; error: string | null; role?: string; capture?: Capture
  checks: Array<{ label: string; result: string; detail: string }>
}
export type Run = {
  status?: string; finished_at?: string; signals?: string[]; duration_ms?: number; steps?: RunStep[]; log?: string
  screenshots?: Array<{ label: string; file: string }>
}
export type Check = {
  id: string; ref: string; position: number; definition: CheckDef; approval_status: 'approved' | 'draft'
  fingerprint: string; approval_problem: string | null; run_status: 'not_run' | 'running' | 'done'; review: Review; run: Run
}
export type CoverageStep = { module: string; step: string; action: string; who: string; done_when: string }
export type RoundSettings = {
  scope: string; basis: string; summary: string
  viewport_width: number | null; viewport_height: number | null; latitude: number | null; longitude: number | null
  coverage: CoverageStep[]; questions: string[]; improvements: string[]; observations: string[]; remaining: string[]; notes: string[]
}
export type Counts = Record<UatResult, number> & { total: number; approved: number; done: number; needs_review: number }
export type TestRound = {
  id: string; title: string; environment_id: string | null; environment: string | null; status: string
  created_at: string; updated_at: string; published_round_id: string | null; counts: Counts
  progress: { total: number; done: number; current: string | null; pausing: boolean; stopping: boolean } | null
  last_run: { ended: string; detail: string; at: string } | null; retest_of: string | null
}
export type RoundDetail = TestRound & {
  settings: RoundSettings; checks: Check[]
  coverage: Array<{ module: string; step: string; action: string; state: UatCoverageState; note: string }>
  access: Array<{ group: string; title: string; module: string; roles: Record<string, { access: string; result: UatResult | null; run_status: string; check_id: string }> }>
  records: Array<{ id: string; module: string; name: string }>; record_name: string | null
}

export const STATUS_LABELS: Record<string, string> = {
  draft: 'Not started', running: 'Running', paused: 'Paused', stopped: 'Stopped', finished: 'Finished',
  failed: 'Stopped with an error', interrupted: 'Interrupted',
}
export const ROLE_KINDS: Record<RoleKind, string> = {
  demo: 'Demo account', credential: 'Saved login', session: 'Saved browser sign-in', none: 'No sign-in',
}

export function send<T>(path: string, method: string, body?: unknown) {
  return request<T>(path, body === undefined ? { method } : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
}

export function upload<T>(path: string, file: File) {
  const body = new FormData()
  body.append('file', file)
  return request<T>(path, { method: 'POST', body })
}

export function message(err: unknown, fallback: string) { return err instanceof Error ? err.message : fallback }

export function toInput(d: CheckDef): CheckInput {
  const { writes_data: _w, data_changes: _d, automatic: _a, roles_used: _r, questions: _q, generated: _g, ...input } = d
  return input
}

export function blankCheck(role = ''): CheckInput {
  return { title: '', module: '', role, type: 'Workflow', expected: '', steps: '', review: false, depends_on: '',
    workflow_module: '', workflow_step: '', linked_creates: false, write_exceptions: [], group: '', access: '', source_key: '', covers: [] }
}
