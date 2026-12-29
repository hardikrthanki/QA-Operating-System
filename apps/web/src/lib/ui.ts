import type { Project, ProjectProfile, TestingPath } from './types'

export function cx(...values: Array<string | false | undefined>) {
  return values.filter(Boolean).join(' ')
}

export function time(value: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

export const scenarioTypeLabels: Record<string, string> = {
  positive: 'Functional',
  negative: 'Negative',
  boundary: 'Boundary',
  logic: 'Logic',
  business_rule: 'Business rule',
  notification: 'Notification',
  audit_logging: 'Audit logging',
  concurrency: 'Concurrency',
  edge_case: 'Edge case',
  performance: 'Performance',
  security: 'Security: access control',
  security_auth: 'Security: authentication',
  security_input: 'Security: input & injection',
  security_data: 'Security: sensitive data',
  security_abuse: 'Security: business abuse',
  security_rate: 'Security: rate limiting',
  security_audit: 'Security: audit logging',
  security_integration: 'Security: integrations',
  usability: 'Usability',
  responsive: 'Responsive',
  accessibility: 'Accessibility',
  navigation: 'Navigation',
  non_functional: 'Non-functional',
}

export const owaspCategories: Record<string, string> = {
  security: 'A01 Broken Access Control',
  security_auth: 'A07 Identification and Authentication Failures',
  security_input: 'A03 Injection',
  security_data: 'A02 Cryptographic Failures',
  security_abuse: 'A04 Insecure Design',
  security_rate: 'A07 Identification and Authentication Failures',
  security_audit: 'A09 Security Logging and Monitoring Failures',
  security_integration: 'A08 Software and Data Integrity Failures',
}

export function scenarioTypeLabel(value: string) {
  return scenarioTypeLabels[value] || value
}

export function isSecurityType(value: string) {
  return value === 'security' || value.startsWith('security_')
}

export function shortCaseId(displayId?: string | null, fallback = 'Test case') {
  if (!displayId) return fallback
  const parts = displayId.split('-').filter(Boolean)
  return parts.length >= 3 ? parts.slice(0, 3).join('-') : displayId
}

export function sectionName(pageRef?: string | null, section?: string | null) {
  if (section) return section
  if (pageRef && pageRef.includes('·')) return pageRef.split('·').slice(1).join('·').trim() || 'Unsorted'
  return pageRef || 'Unsorted'
}

export function priorityRank(value?: string | null) {
  return value === 'P1' ? 1 : value === 'P2' ? 2 : 3
}

// One vocabulary for every screen. Use these helpers instead of showing raw values like `pending` or `PASS`.
const APPROVAL_LABELS: Record<string, string> = { pending: 'Pending review', approved: 'Approved', rejected: 'Rejected' }
const RESULT_LABELS: Record<string, string> = { PASS: 'Passed', FAIL: 'Failed', BLOCKED: 'Blocked', SKIPPED: 'Skipped', NOT_VERIFIED: 'Not verified', NEEDS_EXPECTATION: 'Not verified', INFO: 'Note' }
const FINDING_STATUS_LABELS: Record<string, string> = { open: 'Open', resolved: 'Resolved', accepted: 'Accepted', mitigated: 'Mitigated', out_of_scope: 'Out of scope' }

const humanize = (value: string) => value ? value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ').toLowerCase() : value

/** Approval of a requirement, test case or agent suggestion. */
export function statusLabel(value: string) {
  return APPROVAL_LABELS[value] || humanize(value)
}

/** Latest or recorded test result. No result means the case has not been run. */
export function resultLabel(status?: string | null) {
  return status ? RESULT_LABELS[status] || humanize(status) : 'Not run'
}

export function resultTone(status?: string | null) {
  return status === 'PASS' ? 'success' : status === 'FAIL' ? 'danger' : status === 'INFO' ? 'muted' : status ? 'warning' : 'muted'
}

export function findingStatusLabel(value?: string | null) {
  return value ? FINDING_STATUS_LABELS[value] || humanize(value) : 'Open'
}

export function severityLabel(value?: string | null) {
  return value ? humanize(value) : 'Not rated'
}

/** Where a finding came from: stated in the document, or inferred by QA analysis. */
export function basisLabel(basis?: string | null) {
  return basis === 'explicit' ? 'From the document' : 'QA finding'
}

export function provenanceLabel(value?: string | null) {
  if (value === 'confirmed') return 'Confirmed'
  if (value === 'ai_suggested') return 'Suggested'
  if (value === 'edited') return 'Edited'
  return 'Imported'
}

export const profileDefaults = (): ProjectProfile => ({
  repository_provider: 'Local',
  application_type: 'Web',
  automation_framework: '',
  api_testing: { enabled: false, framework: '', base_url: '', collection_path: '', auth_type: 'None' },
  database_type: 'SQLite',
  environment_names: ['Local', 'Dev', 'QA', 'UAT', 'Staging', 'Prod'],
  capabilities: { requirements: true, source_analysis: false, api_testing: false, web_testing: true, mobile_testing: false, database_validation: false, evidence_reporting: true },
})

/** The project's testing path; projects created before the choice existed follow whether a document is uploaded. */
export function testingPath(project: Project | null, summary?: { source_file: string | null } | null): TestingPath {
  return project?.profile?.testing_path || (summary?.source_file ? 'document' : 'existing_app')
}

export function hydrateProfile(value?: Partial<ProjectProfile> | null): ProjectProfile {
  const defaults = profileDefaults()
  return {
    ...defaults,
    ...value,
    api_testing: { ...defaults.api_testing, ...value?.api_testing },
    capabilities: { ...defaults.capabilities, ...value?.capabilities },
    environment_names: value?.environment_names || defaults.environment_names,
  }
}
