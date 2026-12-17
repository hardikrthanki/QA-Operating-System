export type Environment = { id: string; name: string; base_url: string | null; is_read_only: boolean; is_allowlisted: boolean; sqlite_db_path?: string | null }
export type ProjectProfile = {
  repository_provider: 'GitHub' | 'Azure Repos' | 'Local'
  application_type: 'Web' | 'Mobile' | 'Both'
  automation_framework: string
  api_testing: { enabled: boolean; framework?: string; base_url?: string; collection_path?: string; auth_type?: string }
  database_type: string
  environment_names: string[]
  capabilities: Record<string, boolean>
}
export type Project = {
  id: string; name: string; description: string; profile: ProjectProfile; repo_path: string | null;
  local_storage_path: string; git_branch: string | null; git_commit: string | null; status: string;
  created_at: string; environments: Environment[]
}
export type Health = { status: string; database: string; runtime_root: string; version: string }
export type Audit = { id: string; action: string; entity_type: string; created_at: string; details: Record<string, unknown> }
export type CredentialStatus = { available: boolean; credential_names: string[]; backend: string; message: string | null }
export type Source = { id: string; file_name: string; imported_at: string; candidate_count: number }
export type Requirement = { id: string; rule_text: string; actors: string[]; category: string; provenance: string; confidence: number | null; approval_status: string; page_ref: string | null }
export type TestCase = { id: string; title: string; scenario_type: string; steps: string[]; expected_result: string; eligibility: 'AUTO' | 'MANUAL'; status: string; approval_status: string }
export type Execution = { id: string; status: string; logs: string; screenshot_path: string | null; db_check_result: string; evidence: { id: string; kind: string; content_sha256: string }[] }
