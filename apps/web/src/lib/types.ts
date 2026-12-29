export type Environment = { id: string; name: string; base_url: string | null; is_read_only: boolean; is_allowlisted: boolean; allows_test_writes?: boolean; sqlite_db_path?: string | null }
export type ProjectProfile = {
  repository_provider: 'GitHub' | 'Azure Repos' | 'Local'
  application_type: 'Web' | 'Mobile' | 'Both'
  automation_framework: string
  api_testing: { enabled: boolean; framework?: string; base_url?: string; collection_path?: string; auth_type?: string }
  database_type: string
  environment_names: string[]
  capabilities: Record<string, boolean>
  /** Chosen at creation: test from a product document, or test the existing app by exploring it. */
  testing_path?: TestingPath
}
export type TestingPath = 'document' | 'existing_app'
export type Project = {
  id: string; name: string; description: string; profile: ProjectProfile; repo_path: string | null;
  local_storage_path: string; git_branch: string | null; git_commit: string | null; status: string;
  created_at: string; environments: Environment[]
}
export type Health = { status: string; database: string; runtime_root: string; version: string; gateway?: string; core?: string }
export type Audit = { id: string; action: string; entity_type: string; created_at: string; details: Record<string, unknown> }
export type CredentialStatus = { available: boolean; credential_names: string[]; backend: string; message: string | null }
export type Source = { id: string; file_name: string; file_hash?: string; imported_at: string; candidate_count: number; version?: number }
export type AnalysisItemStatus = 'open' | 'resolved' | 'accepted' | 'mitigated' | 'out_of_scope'
export type AnalysisItem = {
  title: string; description: string; source_refs: string[]; basis: 'explicit' | 'inferred';
  severity: 'critical' | 'high' | 'medium' | 'low' | null
  evidence?: string | null; reason?: string | null; impact?: string | null
  status?: AnalysisItemStatus
  resolution_note?: string | null
  resolved_at?: string | null
  promoted_requirement_id?: string | null
}
export type SourceAnalysis = {
  source_id: string; source_hash: string; source_file_name: string; analyzed_at: string;
  status: 'draft' | 'reviewed'; summary: string; flows: AnalysisItem[];
  business_rules: AnalysisItem[]; dependencies: AnalysisItem[]; risks: AnalysisItem[];
  questions: AnalysisItem[]; assumptions: AnalysisItem[]; gaps: AnalysisItem[]; analysis_note: string
}
export type Requirement = { id: string; rule_text: string; actors: string[]; category: string; provenance: string; confidence: number | null; approval_status: string; page_ref: string | null; source_id?: string | null; priority?: string; section?: string; applicable_types?: string[]; review_kind?: string | null; review_reason?: string | null }
export type TestCaseStep = { number: number; action: string; expected: string }
export type TestCaseDetails = {
  preconditions?: string[]
  test_data?: string[]
  steps?: TestCaseStep[]
  related?: Record<string, AnalysisItem[]>
  security?: { category: string; label: string; owasp: string } | null
  trace?: { source_file?: string | null; page_ref?: string | null; requirement_id?: string | null; requirement_text?: string | null; requirement_status?: string | null; scenario_id?: string; scenario_type?: string }
}
export type TestCase = { id: string; display_id?: string | null; requirement_id: string | null; rule_id?: string | null; title: string; scenario_type: string; steps: string[]; expected_result: string; eligibility: 'AUTO' | 'MANUAL'; status: string; approval_status: string; details?: TestCaseDetails; priority?: string; section?: string; step_count?: number | null; last_execution_status?: string | null; last_executed_at?: string | null }
export type BusinessRule = { id: string; source_id: string | null; requirement_id: string | null; page_ref: string | null; rule_text: string; provenance: string; approval_status: string }
export type ApprovalQueue = {
  analysis_status: string | null
  pending_requirements: Requirement[]
  pending_requirement_count: number
  pending_scenarios: TestCase[]
  pending_scenario_count: number
  smoke: TestCase | null
  questions: { title: string; description: string; source_refs: string[] }[]
  gaps: { title: string; description: string; source_refs: string[] }[]
}
export type ValidationIssue = { severity: string; area: string; message: string }
export type QualityGrade = 'good' | 'fair' | 'poor'
export type QualityIssue = { code: string; severity: 'high' | 'medium' | 'low'; label: string; message: string }
export type CaseQuality = { id: string; score: number; grade: QualityGrade; issues: QualityIssue[] }
export type CoverageRow = { type: string; applicable: number; approved: number; pending: number; missing: number; owasp: string | null }
export type CoverageGap = { requirement_id: string; rule_text: string; page_ref: string | null; missing: string[] }
export type QualitySample = {
  id: string; created_at: string; pool: 'pending' | 'approved'; pool_size: number; case_ids: string[]
  verdicts: Record<string, { verdict: 'good' | 'needs_fix'; note?: string; at: string }>
  reviewed: number; good: number; needs_fix: number; pass_rate: number | null; advice: string
}
export type QualityReport = {
  summary: { cases: number; good: number; fair: number; poor: number; average_score: number }
  issues: { code: string; label: string; severity: 'high' | 'medium' | 'low'; count: number }[]
  cases: CaseQuality[]
  coverage: { approved_requirements: number; complete: number; with_gaps: number; types: CoverageRow[]; gaps: CoverageGap[] }
  sample: QualitySample | null
}
export type ImpactRequirement = { requirement_id: string; rule_text: string; page_ref: string | null; approval_status: string }
export type ImpactItem = {
  id: string; kind: 'changed' | 'added' | 'removed'; status: 'open' | 'info' | 'resolved'
  similarity?: number; old?: ImpactRequirement; new?: ImpactRequirement
  affected_cases: string[]; affected_approved: number
  action?: string; resolved_at?: string; cases_rejected?: number; cases_created?: number
}
export type SourceImpact = {
  source_id: string; previous_source_id: string; previous_file_name: string; compared_at: string
  counts: { unchanged: number; changed: number; added: number; removed: number; carried: number }
  items: ImpactItem[]; open: number
}
export type ExecutionProgress = { total: number; passed: number; failed: number; blocked: number; skipped: number; not_verified: number; not_run: number }
export type ProjectDashboardItem = {
  project_id: string
  project_name: string
  status: string
  stage: string
  source_file: string | null
  analysis_status: string | null
  requirements: { total: number; pending: number; approved: number; rejected: number }
  scenarios: { approved: number; pending: number; total: number }
  execution: ExecutionProgress
  open_questions: number
  open_gaps: number
  needs_person: number
}
export type ProjectSummary = ProjectDashboardItem & {
  qa: QaStatus
}
export type RunBucket = ExecutionProgress
export type DashboardCoverage = { approved_requirements: number; with_test_cases: number; executed: number; all_passed: number }
export type DashboardProject = ProjectDashboardItem & {
  coverage: DashboardCoverage
  open_risks: number
  by_priority: Record<string, RunBucket>
  by_type: Record<string, RunBucket>
  last_run_at: string | null
  flows?: FlowStatus
}
/** Latest result of each approved, visible end-to-end flow. */
export type FlowStatus = {
  approved: number; passed: number; failed: number; not_verified: number; not_run: number
  last_run_at: string | null
  attention: { plan_id: string; title: string; result: string; run_id: string | null; finished_at: string | null }[]
}
export type TrendDay = { date: string; passed: number; failed: number; blocked: number; skipped: number; not_verified: number }
export type DashboardOverview = {
  totals: {
    projects: number; active_projects: number
    requirements_approved: number; requirements_total: number
    cases_approved: number; cases_total: number
    open_questions: number; open_gaps: number; open_risks: number; needs_person: number
    execution: RunBucket
    coverage: DashboardCoverage
  }
  projects: DashboardProject[]
  by_priority: Record<string, RunBucket>
  by_type: Record<string, RunBucket>
  trend: TrendDay[]
}
export type DashboardProjectDetail = DashboardProject & {
  sections: { section: string; requirements_approved: number; requirements_pending: number; cases: RunBucket }[]
  failures: { id: string; display_id: string; title: string; status: string; section: string; page_ref: string | null; executed_at: string; notes: string }[]
  findings: { kind: 'question' | 'gap' | 'risk'; title: string; description: string; source_refs: string[] }[]
  trend: TrendDay[]
}
export type QaStatus = {
  source_file: string | null
  analysis_status: string | null
  questions: { title: string; description: string; source_refs: string[] }[]
  review: { id: string; rule_text: string; page_ref: string | null; reason: string }[]
  review_count: number
  clear_pending: number
  labels_pending: number
  approved_labels: { id: string; rule_text: string; page_ref: string | null; reason: string }[]
  approved_label_count: number
  pending_scenarios: number
  scenario_total: number
  scenario_approved: number
  ready_to_run: boolean
  can_run?: boolean
  gaps?: { title: string; description: string; source_refs: string[] }[]
  gap_count?: number
  smoke?: { id: string; title: string; approval_status: string; status: string } | null
  approved_without_cases?: number
}
export type QaRunResult = {
  ran: boolean
  message: string
  requirements?: { clear_suggested: number; labels_flagged: number; left_for_review: number; duplicates_flagged: number }
  scenarios?: { created: number; ready: number; left_for_review: number; duplicates_skipped: number }
  status: QaStatus
}
export type UploadCheck = { key: string; label: string; status: 'pass' | 'warn' | 'fail'; detail: string; examples: string[] }
export type ValidationReport = {
  checks?: UploadCheck[]
  source: { id: string; file_name: string; file_hash: string } | null
  analysis: Record<string, number | string>
  requirements: { total: number; pending: number; approved: number; rejected: number; missing_source_ref: number }
  scenarios: { total: number; pending: number; approved: number; rejected?: number; generic_steps: number; detailed: number }
  issues: ValidationIssue[]
  ready_for_export: boolean
  added_requirements?: number
  cleaned_citations?: number
  repaired_refs?: number
}
export type Execution = { id: string; test_case_id?: string; environment_id?: string; status: string; logs: string; screenshot_path: string | null; db_check_result: string; executed_at?: string; evidence: { id: string; kind: string; content_sha256: string }[] }
