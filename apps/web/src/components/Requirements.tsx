import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowDownToLine, ArrowUpRight, Check, ChevronDown, FileText, FolderGit2, LockKeyhole, Pencil, Plus, RefreshCw, Share2, ShieldCheck, Sparkles, Upload, X } from 'lucide-react'
import { API, downloadFile, request } from '../lib/api'
import type { AnalysisItem, Execution, Project, ProjectSummary, Requirement, Source, SourceAnalysis, TestCase, ValidationReport } from '../lib/types'
import { basisLabel, cx, findingStatusLabel, priorityRank, provenanceLabel, resultLabel, scenarioTypeLabel, scenarioTypeLabels, sectionName, severityLabel, shortCaseId, statusLabel, time } from '../lib/ui'
import type { Screen } from './Shell'
import { ClampText, groupBy, LoadingPanel, NumberedList, PriorityBadge, ScanGroup, TypeChips } from './Scan'
import { UploadCheckPanel, ValidationPanel } from './ValidationPanel'
import { VersionImpact } from './VersionImpact'
import { NextStep } from './NextStep'

const kindLabels: Record<string, { label: string; className: string }> = {
  clear: { label: 'Looks clear', className: 'kind-clear' },
  label: { label: 'Heading, not a rule', className: 'kind-label' },
  unclear: { label: 'Needs a closer read', className: 'kind-unclear' },
}

type ReviewTab = 'understanding' | 'business_rules' | 'dependencies' | 'risks' | 'questions' | 'gaps' | 'assumptions'
type AnalysisSection = 'flows' | 'business_rules' | 'dependencies' | 'risks' | 'questions' | 'gaps' | 'assumptions'
type WorkSection = 'review' | 'requirements' | 'scenarios'

const reviewTabs: { id: ReviewTab; step: string; label: string }[] = [
  { id: 'understanding', step: '1', label: 'My understanding' },
  { id: 'business_rules', step: '2', label: 'Business rules' },
  { id: 'dependencies', step: '3', label: 'Dependencies' },
  { id: 'risks', step: '4', label: 'Risks' },
  { id: 'questions', step: '5', label: 'Open questions' },
  { id: 'gaps', step: '6', label: 'Gaps' },
  { id: 'assumptions', step: '7', label: 'Assumptions' },
]

const reviewGuide: Record<ReviewTab, { what: string; how: string; next: string }> = {
  understanding: {
    what: 'This is PIOS’s first reading of the uploaded document: what the product does, and the main journeys such as subscribe, pay, or cancel.',
    how: 'Read the summary and each journey. If something is wrong or incomplete, click Edit, fix it, then Save this step.',
    next: 'When this reading looks right, continue to Business rules.',
  },
  business_rules: {
    what: 'These are the rules the product must follow. They come from the document, for example who can subscribe or what happens after payment.',
    how: 'Check each rule against the specification. Edit a rule if the wording is unclear. Add a finding only if a real rule is missing.',
    next: 'After the rules look complete, continue to Dependencies.',
  },
  dependencies: {
    what: 'These are the services, data, or other systems the journeys rely on, such as payment, email, or account records.',
    how: 'Confirm each dependency is real. Edit or remove anything that is not needed for testing.',
    next: 'Then continue to Risks.',
  },
  risks: {
    what: 'These are problems that could hurt customers, billing, or delivery if they are not tested.',
    how: 'Read each risk, keep the ones that matter, and rewrite any that are too vague to test.',
    next: 'Then continue to Open questions.',
  },
  questions: {
    what: 'These are decisions the document does not answer yet. They are not requirements until someone confirms them.',
    how: 'Answer a question in the description if you already know the decision, or leave it open for the product owner.',
    next: 'Then continue to Gaps.',
  },
  gaps: {
    what: 'These are missing, unclear, or unfinished statements in the document, such as TBD items or rules that depend on “where applicable”.',
    how: 'Keep a gap if testing cannot proceed without a decision. Remove it if the document already answers it.',
    next: 'Then continue to Assumptions.',
  },
  assumptions: {
    what: 'These are working interpretations PIOS used while reading the document. They are not confirmed facts.',
    how: 'Confirm, rewrite, or remove each assumption before you treat the requirements as final.',
    next: 'After assumptions, continue to Requirements and approve the extracted rules.',
  },
}

const analysisTabTitles: Record<ReviewTab | 'workflow' | 'scenarios', string> = {
  understanding: 'My understanding', business_rules: 'Business rules', dependencies: 'Dependencies',
  risks: 'Risks', questions: 'Open questions', gaps: 'Gaps', assumptions: 'Assumptions', workflow: 'Requirements', scenarios: 'Draft test cases',
}

const emptyItem = (): AnalysisItem => ({ title: '', description: '', source_refs: [], basis: 'inferred', severity: null })

function evidenceRepeatsDescription(item: AnalysisItem) {
  const quoted = (item.evidence || '').replace(/^["“]|["”]\s*\([^)]*\)$/g, '').replace(/…$/, '').trim().toLowerCase()
  return !quoted || item.description.toLowerCase().includes(quoted)
}

function FindingDetail({ item }: { item: AnalysisItem }) {
  const rows: Array<[string, string]> = []
  if (item.evidence && !evidenceRepeatsDescription(item)) rows.push(['What the document says', item.evidence])
  if (item.reason) rows.push(['Why we flagged this', item.reason])
  if (item.impact) rows.push(['How to test it', item.impact])
  if (!rows.length) return null
  return <dl className="finding-detail">{rows.map(([label, value]) => {
    const lines = value.split('\n').map(line => line.trim()).filter(Boolean)
    return <div key={label} className={label.startsWith('What the document') ? 'evidence' : undefined}><dt>{label}</dt><dd>{lines.length > 1 ? <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul> : value}</dd></div>
  })}</dl>
}

function formatAnalysisItem(item: AnalysisItem) {
  const badges = [basisLabel(item.basis), item.severity ? severityLabel(item.severity) : ''].filter(Boolean).join(' · ')
  const refs = item.source_refs.length ? `\n\nSource references: ${item.source_refs.join('; ')}` : ''
  const detail = [
    item.evidence && !evidenceRepeatsDescription(item) ? `**What the document says:** ${item.evidence}` : '',
    item.reason ? `**Why we flagged this:** ${item.reason}` : '',
    item.impact ? `**How to test it:** ${item.impact}` : '',
  ].filter(Boolean).join('\n\n')
  return `### ${item.title}${badges ? ` (${badges})` : ''}\n\n${item.description}${detail ? `\n\n${detail}` : ''}${refs}`
}

function buildAnalysisMarkdown({
  tab, projectName, sourceName, analysis, requirements, cases,
}: {
  tab: ReviewTab | 'workflow' | 'scenarios'; projectName: string; sourceName: string; analysis: SourceAnalysis | null
  requirements: Requirement[]; cases: TestCase[]
}) {
  const lines = [`# ${analysisTabTitles[tab]}`, '', `- Project: ${projectName}`, `- Source: ${sourceName || 'No source selected'}`, `- Analysis status: ${analysis?.status || 'Not available'}`, '']
  if (tab === 'understanding') {
    if (!analysis) lines.push('No source analysis has been saved for this document.')
    else {
      lines.push(analysis.summary, '')
      for (const flow of analysis.flows) lines.push(formatAnalysisItem(flow), '')
    }
  } else if (tab === 'workflow') {
    lines.push('## Requirements', '')
    lines.push(requirements.length ? requirements.map((item, index) => [`### Requirement ${index + 1} · ${item.approval_status}`, '', item.rule_text, `Category: ${item.category}`, `Actors: ${item.actors.length ? item.actors.join(', ') : 'Not identified'}`, item.page_ref ? `Source reference: ${item.page_ref}` : ''].filter(Boolean).join('\n')).join('\n\n') : 'No requirement candidates are available.')
  } else if (tab === 'scenarios') {
    lines.push(cases.length ? cases.map(item => [`### ${item.display_id || item.title}`, '', `- Type: ${item.scenario_type}`, `- Automation: ${item.eligibility}`, `- Review status: ${item.approval_status}`, `- Expected result: ${item.expected_result}`, `- Steps: ${item.step_count ?? item.steps.length}`].join('\n')).join('\n\n') : 'No test cases are available.')
  } else {
    const items = tab === 'business_rules' ? analysis?.business_rules : tab === 'dependencies' ? analysis?.dependencies : tab === 'risks' ? analysis?.risks : tab === 'questions' ? analysis?.questions : tab === 'gaps' ? analysis?.gaps : analysis?.assumptions
    lines.push(analysisTabTitles[tab], '', items?.length ? items.map(formatAnalysisItem).join('\n\n') : 'No findings have been saved in this section.')
  }
  if (analysis?.analysis_note) lines.push('', '## Review note', '', analysis.analysis_note)
  lines.push('', '---', 'Shared from PIOS. Review source references before making decisions.')
  return lines.join('\n')
}

function safeFilePart(value: string) {
  return value.trim().replace(/[<>:"/\\|?*\u0000-\u001f]/g, '-').replace(/\s+/g, '-').replace(/-+/g, '-').slice(0, 80) || 'analysis'
}

export function Requirements({ active, notify, mutate, section, onNavigate, summary, busy, onRunQa, dataVersion }: {
  active: Project | null
  notify: (text: string, kind?: 'success' | 'error') => void
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  section: WorkSection
  onNavigate: (screen: Screen) => void
  summary: ProjectSummary | null
  busy: boolean
  onRunQa: () => void
  dataVersion: number
}) {
  const [sources, setSources] = useState<Source[]>([])
  const [requirements, setRequirements] = useState<Requirement[]>([])
  const [cases, setCases] = useState<TestCase[]>([])
  const [smokeCase, setSmokeCase] = useState<TestCase | null>(null)
  const [runs, setRuns] = useState<Execution[]>([])
  const [analysis, setAnalysis] = useState<SourceAnalysis | null>(null)
  const [report, setReport] = useState<ValidationReport | null>(null)
  const [analysisSourceId, setAnalysisSourceId] = useState('')
  const [reviewTab, setReviewTab] = useState<ReviewTab>('understanding')
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadMode, setUploadMode] = useState<'new_document' | 'new_version'>('new_document')
  const [compareSourceId, setCompareSourceId] = useState('')
  const [selectedEnv, setSelectedEnv] = useState('')
  const [requirementQuery, setRequirementQuery] = useState('')
  const [requirementFilter, setRequirementFilter] = useState('pending')
  const [requirementPriority, setRequirementPriority] = useState('all')
  const [requirementKind, setRequirementKind] = useState('all')
  const [requirementPage, setRequirementPage] = useState(0)
  const [caseFilter, setCaseFilter] = useState('pending')
  const [caseType, setCaseType] = useState('all')
  const [caseQuery, setCaseQuery] = useState('')
  const [casePriority, setCasePriority] = useState('all')
  const [editingRequirement, setEditingRequirement] = useState<string | null>(null)
  const [editingCase, setEditingCase] = useState<string | null>(null)
  const [selectedReqIds, setSelectedReqIds] = useState<Set<string>>(new Set())
  const [selectedCaseIds, setSelectedCaseIds] = useState<Set<string>>(new Set())
  const [casePage, setCasePage] = useState(0)
  const [loading, setLoading] = useState(true)
  const allowedEnvs = useMemo(() => active?.environments.filter(env => env.is_allowlisted && !env.is_read_only && env.base_url) || [], [active])

  const refresh = useCallback(async () => {
    if (!active) { setSources([]); setRequirements([]); setCases([]); setSmokeCase(null); setRuns([]); setAnalysis(null); setAnalysisSourceId(''); setReport(null); setLoading(false); return }
    setLoading(true)
    try {
      const sourceData = await request<Source[]>(`/projects/${active.id}/sources`)
      const selectedSource = sourceData.find(source => source.id === analysisSourceId) || sourceData[0] || null
      setSources(sourceData)
      setAnalysisSourceId(selectedSource?.id || '')
      if (section === 'review') {
        const [validation, analysisData] = await Promise.all([
          request<ValidationReport>(`/projects/${active.id}/validation?brief=true&checks=true`),
          selectedSource ? request<SourceAnalysis | null>(`/projects/${active.id}/sources/${selectedSource.id}/analysis`) : Promise.resolve(null),
        ])
        setReport(validation); setAnalysis(analysisData)
      } else if (section === 'requirements') {
        const [requirementData, validation] = await Promise.all([
          request<Requirement[]>(`/projects/${active.id}/requirements`),
          request<ValidationReport>(`/projects/${active.id}/validation?brief=true`),
        ])
        setRequirements(requirementData); setReport(validation)
      } else {
        const [caseData, runData] = await Promise.all([
          request<TestCase[]>(`/projects/${active.id}/test-cases?compact=true`),
          request<Execution[]>(`/projects/${active.id}/executions`),
        ])
        const linked = caseData.filter(item => item.requirement_id)
        setCases(linked); setSmokeCase(caseData.find(item => !item.requirement_id && item.eligibility === 'AUTO') || null); setRuns(runData)
        setCaseFilter(current => current === 'pending' && !linked.some(item => item.approval_status === 'pending') ? 'approved' : current)
        setSelectedEnv(current => allowedEnvs.some(env => env.id === current) ? current : allowedEnvs[0]?.id || '')
      }
    } finally {
      setLoading(false)
    }
  }, [active, allowedEnvs, analysisSourceId, section])

  useEffect(() => { refresh().catch(error => notify(error instanceof Error ? error.message : 'Could not load project QA data', 'error')) }, [refresh, notify, dataVersion])
  useEffect(() => { setReviewTab('understanding') }, [active?.id])
  useEffect(() => { window.scrollTo(0, 0) }, [section, reviewTab])

  async function upload(event: FormEvent) {
    event.preventDefault(); if (!active || !selectedFile) return
    const form = new FormData()
    form.append('file', selectedFile)
    if (sources.length > 0) {
      form.append('mode', uploadMode)
      if (uploadMode === 'new_version') {
        const target = compareSourceId || sourceForAnalysis?.id || sources[0]?.id || ''
        if (target) form.append('compare_to_source_id', target)
      }
    } else {
      form.append('mode', 'new_document')
    }
    const msg = sources.length > 0 && uploadMode === 'new_version'
      ? 'New version imported and compared. Review the changes below.'
      : 'Document imported. Next: decide the requirements PIOS found in it.'
    await mutate(() => request<Source>(`/projects/${active.id}/sources`, { method: 'POST', body: form }), msg, async source => {
      setSelectedFile(null); setUploadOpen(false); setUploadMode('new_document'); setCompareSourceId(''); setAnalysisSourceId(source.id); setReviewTab('understanding'); await refresh()
    })
  }
  async function recheckDocument() {
    if (!active || !sourceForAnalysis) return
    await mutate(() => request<ValidationReport>(`/projects/${active.id}/sources/${sourceForAnalysis.id}/revalidate`, { method: 'POST' }), 'Uploaded document re-checked. Review the validation report.', refresh)
  }
  async function exportExcel() {
    if (!active) return
    try { await downloadFile(`/projects/${active.id}/export.xlsx`, `${active.name}-scenarios-test-cases.xlsx`); notify('Excel export downloaded.') }
    catch (error) { notify(error instanceof Error ? error.message : 'Excel export failed', 'error') }
  }
  async function saveAnalysis(next: SourceAnalysis, message: string) {
    if (!active) return
    const cleaned = {
      ...next,
      status: 'draft' as const,
      summary: next.summary.trim() || 'Summary still needs a review.',
      flows: next.flows.filter(item => item.title.trim() && item.description.trim()),
      business_rules: next.business_rules.filter(item => item.title.trim() && item.description.trim()),
      dependencies: next.dependencies.filter(item => item.title.trim() && item.description.trim()),
      risks: next.risks.filter(item => item.title.trim() && item.description.trim()),
      questions: next.questions.filter(item => item.title.trim() && item.description.trim()),
      gaps: (next.gaps || []).filter(item => item.title.trim() && item.description.trim()),
      assumptions: next.assumptions.filter(item => item.title.trim() && item.description.trim()),
    }
    await mutate(() => request<SourceAnalysis>(`/projects/${active.id}/sources/${next.source_id}/analysis`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cleaned) }), message, saved => { setAnalysis(saved) })
  }
  async function markAnalysis(status: 'draft' | 'reviewed') {
    if (!active || !analysis) return
    await mutate(() => request<SourceAnalysis>(`/projects/${active.id}/sources/${analysis.source_id}/analysis`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status }) }), status === 'reviewed' ? 'Document review marked complete.' : 'Document review reopened for editing.', saved => { setAnalysis(saved) })
  }
  async function saveRequirement(item: Requirement, updates: Partial<Requirement> & { approval_status?: string }) {
    if (!active) return
    await mutate(
      () => request<Requirement>(`/projects/${active.id}/requirements/${item.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(updates) }),
      updates.approval_status === 'approved' ? 'Requirement approved.' : updates.approval_status === 'rejected' ? 'Requirement rejected.' : 'Requirement saved. Review it again before test cases are written.',
      saved => {
        setEditingRequirement(null)
        setRequirements(current => current.map(entry => entry.id === item.id ? { ...entry, ...saved } : entry))
        setSelectedReqIds(current => { if (!current.has(item.id)) return current; const next = new Set(current); next.delete(item.id); return next })
      },
    )
  }
  async function generateOne(item: Requirement) {
    if (!active) return
    await mutate(() => request(`/projects/${active.id}/requirements/${item.id}/test-cases`, { method: 'POST' }), 'Draft test cases written for this requirement. Review them on Test design.', async () => { await refresh(); onNavigate('scenarios') })
  }
  async function generateApproved() {
    if (!active) return
    await mutate(() => request<{ created: number }>(`/projects/${active.id}/requirements/generate-test-cases`, { method: 'POST' }), 'Draft test cases written for approved requirements. Review them on Test design.', async () => { await refresh(); onNavigate('scenarios') })
  }
  async function rebuildAnalysis() {
    if (!active || !sourceForAnalysis) return
    await mutate(() => request<SourceAnalysis>(`/projects/${active.id}/sources/${sourceForAnalysis.id}/analysis/rebuild`, { method: 'POST' }), 'Analysis rebuilt from the document. Resolved and promoted findings were kept.', refresh)
  }
  async function runRequirementAgent() {
    if (!active || !sourceForAnalysis) return
    await mutate(() => request<{ items_inserted: number; items_rejected: number }>(`/projects/${active.id}/agents/requirement/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_id: sourceForAnalysis.id, provider: 'local' }) }), 'Requirement Agent finished (local, zero-cost). New items are pending your approval.', async result => { notify(`Requirement Agent added ${result.items_inserted} pending item(s) (${result.items_rejected} rejected by gate).`); await refresh() })
  }
  async function runTestDesignAgent() {
    if (!active) return
    await mutate(() => request<{ items_inserted: number; items_rejected: number }>(`/projects/${active.id}/agents/test-design/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider: 'local' }) }), 'Test Design Agent finished (local, zero-cost). New draft test cases wait for your review.', async result => { notify(`Test Design Agent added ${result.items_inserted} draft test case(s) (${result.items_rejected} rejected by gate).`); await refresh() })
  }
  async function suggestRules() {
    if (!active || !analysis) return
    const input = [analysis.summary, ...analysis.business_rules.map(item => item.description)].filter(Boolean).join('\n')
    await mutate(() => request(`/projects/${active.id}/ai/invoke`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ operation: 'rule_extraction', provider: 'manual', project_id: active.id, source_id: analysis.source_id, input_text: input }) }), 'Suggested rules were added as pending. Review them on Requirements before approval.', refresh)
  }
  async function promoteFinding(sectionKey: AnalysisSection, index: number, item: AnalysisItem) {
    if (!active || !analysis) return
    await mutate(() => request<{ analysis: SourceAnalysis }>(`/projects/${active.id}/sources/${analysis.source_id}/analysis/promote`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sectionKey, index, rule_text: item.description || item.title, resolution_note: item.resolution_note || 'Promoted to a pending requirement.' }) }), 'Finding promoted to a pending requirement and marked resolved.', result => { setAnalysis(result.analysis) })
  }
  async function bulkRequirements(ids: string[], approval_status: 'approved' | 'rejected') {
    if (!active || !ids.length) return
    const idSet = new Set(ids)
    await mutate(
      () => request<{ updated: number }>(`/projects/${active.id}/requirements/bulk`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, approval_status }) }),
      `${ids.length} requirements marked ${approval_status}.`,
      () => {
        setRequirements(current => current.map(entry => idSet.has(entry.id) ? { ...entry, approval_status } : entry))
        setSelectedReqIds(current => { const next = new Set(current); ids.forEach(id => next.delete(id)); return next })
      },
    )
  }
  async function bulkCases(ids: string[], approval_status: 'approved' | 'rejected') {
    if (!active || !ids.length) return
    const idSet = new Set(ids)
    await mutate(
      () => request<{ updated: number }>(`/projects/${active.id}/test-cases/bulk`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, approval_status }) }),
      `${ids.length} test cases ${approval_status}.`,
      () => {
        setCases(current => current.map(entry => idSet.has(entry.id) ? { ...entry, approval_status } : entry))
        setSelectedCaseIds(current => { const next = new Set(current); ids.forEach(id => next.delete(id)); return next })
      },
    )
  }
  async function saveCase(item: TestCase, updates: Record<string, unknown>) {
    if (!active) return
    await mutate(
      () => request<TestCase>(`/projects/${active.id}/test-cases/${item.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(updates) }),
      updates.approval_status === 'approved' ? 'Test case approved. It is now in Run Tests.' : updates.approval_status === 'rejected' ? 'Test case rejected.' : 'Test case saved. Approve it again before running.',
      saved => {
        setEditingCase(null)
        setCases(current => current.map(entry => entry.id === item.id ? { ...entry, ...saved } : entry))
        setSelectedCaseIds(current => { if (!current.has(item.id)) return current; const next = new Set(current); next.delete(item.id); return next })
      },
    )
  }
  async function runCase(item: TestCase) {
    if (!active || !selectedEnv) return
    await mutate(() => request<Execution>(`/projects/${active.id}/test-cases/${item.id}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ environment_id: selectedEnv }) }), 'Safe Playwright run completed. Evidence was saved.', refresh)
  }

  const sourceForAnalysis = sources.find(source => source.id === analysisSourceId) || sources[0] || null
  const pendingRequirements = requirements.filter(item => item.approval_status === 'pending').length
  const approvedRequirements = requirements.filter(item => item.approval_status === 'approved').length
  const pendingClearIds = requirements.filter(item => item.approval_status === 'pending' && item.review_kind === 'clear' && item.category !== 'duplicate').map(item => item.id)
  const pendingHeadingIds = requirements.filter(item => item.approval_status === 'pending' && item.review_kind === 'label').map(item => item.id)
  const visibleRequirements = requirements
    .filter(item => (requirementFilter === 'all' || item.approval_status === requirementFilter) && (requirementPriority === 'all' || (item.priority || 'P3') === requirementPriority) && (requirementKind === 'all' || (requirementKind === 'duplicate' ? item.category === 'duplicate' : item.review_kind === requirementKind)) && item.rule_text.toLowerCase().includes(requirementQuery.toLowerCase()))
    .sort((left, right) => sectionName(left.page_ref, left.section).localeCompare(sectionName(right.page_ref, right.section)) || priorityRank(left.priority) - priorityRank(right.priority) || left.rule_text.localeCompare(right.rule_text))
  const pageSize = 20
  const pagedRequirements = visibleRequirements.slice(requirementPage * pageSize, requirementPage * pageSize + pageSize)
  const requirementGroups = groupBy(pagedRequirements, item => sectionName(item.page_ref, item.section))
  const visibleCases = cases
    .filter(item => (caseFilter === 'all' || item.approval_status === caseFilter) && (caseType === 'all' || item.scenario_type === caseType) && (casePriority === 'all' || (item.priority || 'P3') === casePriority) && `${item.title} ${item.display_id || ''} ${item.details?.trace?.requirement_text || ''}`.toLowerCase().includes(caseQuery.toLowerCase()))
    .sort((left, right) => priorityRank(left.priority) - priorityRank(right.priority) || (left.details?.trace?.requirement_text || left.title).localeCompare(right.details?.trace?.requirement_text || right.title))
  const casePageSize = 8
  const caseGroups = groupBy(visibleCases, item => item.requirement_id || item.id)
  const pagedCaseGroups = caseGroups.slice(casePage * casePageSize, casePage * casePageSize + casePageSize)
  const shareTab = section === 'review' ? reviewTab : section === 'requirements' ? 'workflow' : 'scenarios'
  const canShareTab = shareTab === 'workflow' || shareTab === 'scenarios' ? sources.length > 0 || requirements.length > 0 || cases.length > 0 : analysis !== null
  const shareMarkdown = useMemo(() => buildAnalysisMarkdown({ tab: shareTab, projectName: active?.name || 'Project', sourceName: sourceForAnalysis?.file_name || '', analysis, requirements, cases }), [shareTab, active?.name, sourceForAnalysis?.file_name, analysis, requirements, cases])
  const reviewIndex = reviewTabs.findIndex(tab => tab.id === reviewTab)
  const reviewCounts: Record<ReviewTab, number | undefined> = {
    understanding: analysis?.flows.length,
    business_rules: analysis?.business_rules.length,
    dependencies: analysis?.dependencies.length,
    risks: analysis?.risks.length,
    questions: analysis?.questions.length,
    gaps: analysis?.gaps?.length,
    assumptions: analysis?.assumptions.length,
  }

  async function shareCurrentTab() {
    if (!canShareTab) return
    const title = `${active?.name || 'Project'} — ${analysisTabTitles[shareTab]}`
    if (typeof navigator.share === 'function') {
      try { await navigator.share({ title, text: shareMarkdown }); notify(`${analysisTabTitles[shareTab]} shared.`); return }
      catch (error) { if (error instanceof Error && error.name === 'AbortError') return }
    }
    try { await navigator.clipboard.writeText(shareMarkdown); notify(`${analysisTabTitles[shareTab]} copied. Paste it into a message to share.`) }
    catch { notify('Sharing is unavailable in this browser. Use Download instead.', 'error') }
  }
  function downloadCurrentTab() {
    if (!canShareTab || !active) return
    const fileName = `${safeFilePart(active.name)}-${safeFilePart(analysisTabTitles[shareTab])}.md`
    const file = new Blob([shareMarkdown], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(file)
    const link = document.createElement('a')
    link.href = url; link.download = fileName; link.rel = 'noopener'
    document.body.appendChild(link); link.click(); link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    notify(`Downloaded ${fileName}.`)
  }

  function goReview(delta: number) {
    const next = reviewTabs[reviewIndex + delta]
    if (next) setReviewTab(next.id)
    else if (delta > 0) onNavigate('requirements')
    else onNavigate('setup')
  }

  if (!active) return <div className="empty-state panel"><div className="empty-graphic"><FolderGit2 size={28} /></div><h3>Choose a project first</h3><p>Pick a project from the switcher at the top of the menu.</p><button className="primary-btn" title="Return to the Overview." onClick={() => onNavigate('start')}>Go to Overview</button></div>
  if (loading) return <LoadingPanel title="Loading this step" detail="PIOS is reading only the data this screen needs." />

  return <>
    {section === 'review' && <>
      <div className="page-heading">
        <div><h2>Review document</h2><p>Check what PIOS found in your product document, settle open questions and gaps, then mark the review complete.</p>{sourceForAnalysis && <small className="page-meta">{sourceForAnalysis.file_name} · version {sourceForAnalysis.version || 1} · imported {time(sourceForAnalysis.imported_at)}{analysis ? ` · ${analysis.status === 'reviewed' ? 'Review complete' : 'Review in progress'}` : ''}</small>}</div>
        {sources.length > 0 && <div className="heading-actions">
          <button type="button" className="primary-btn" title="Upload another specification document or a new version of an existing one." onClick={() => { setUploadOpen(open => !open); setSelectedFile(null) }}><Upload size={14} />Upload document</button>
          <button className="secondary-btn" title="Optional: run the local Requirement Agent for extra pending rules, actors, dependencies, gaps and questions, each with a quote." onClick={runRequirementAgent} disabled={!sourceForAnalysis}><Sparkles size={14} />Requirement Agent</button>
        </div>}
      </div>
      {sources.length > 0 && uploadOpen && <section className="panel upload-panel" style={{ marginBottom: 16 }}>
        <div className="panel-heading">
          <div><h3>Upload another document</h3><p>Add a separate specification for another module, or upload a revised version of an existing document.</p></div>
          <button type="button" className="icon-btn" aria-label="Close upload panel" onClick={() => { setUploadOpen(false); setSelectedFile(null) }}><X size={16} /></button>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16, padding: '0 16px 12px' }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
            <input type="radio" name="upload-mode" checked={uploadMode === 'new_document'} onChange={() => setUploadMode('new_document')} />
            <span><b>New separate document</b> <small className="muted-note">(own requirements and analysis, no diff)</small></span>
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
            <input type="radio" name="upload-mode" checked={uploadMode === 'new_version'} onChange={() => setUploadMode('new_version')} />
            <span><b>New version of an existing document</b> <small className="muted-note">(compares changes and keeps unchanged approvals)</small></span>
          </label>
          {uploadMode === 'new_version' && sources.length > 1 && <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <small className="muted-note">Compare with:</small>
            <select aria-label="Document to compare with" value={compareSourceId || sourceForAnalysis?.id || ''} onChange={event => setCompareSourceId(event.target.value)}>
              {sources.map(source => <option key={source.id} value={source.id}>{source.file_name}</option>)}
            </select>
          </label>}
        </div>
        <form onSubmit={upload} className="upload-drop">
          <input id="spec-file-add" type="file" accept=".docx,.xlsx,.xlsm,.csv,.txt,.md" onChange={event => setSelectedFile(event.target.files?.[0] || null)} />
          <label htmlFor="spec-file-add" className="upload-icon"><Upload size={20} /></label>
          <div><b>{selectedFile ? selectedFile.name : 'Choose a specification file'}</b><small>{selectedFile ? `${(selectedFile.size / 1024).toFixed(0)} KB · selected` : 'DOCX, XLSX, CSV, TXT, MD · up to 20 MB'}</small></div>
          <button className="primary-btn" title={selectedFile ? 'Import this file and prepare the document review.' : 'Choose a DOCX, Excel, CSV, TXT, or Markdown file first.'} disabled={!selectedFile}><Upload size={15} />Import and analyze</button>
        </form>
      </section>}
      <NextStep summary={summary} screen="review" busy={busy} onNavigate={onNavigate} onRunQa={onRunQa}>
        {analysis?.status !== 'reviewed' && (summary?.open_questions ?? 0) > 0 && <button type="button" className="secondary-btn" onClick={() => setReviewTab('questions')}>Open questions ({summary?.open_questions})</button>}
        {analysis?.status !== 'reviewed' && (summary?.open_gaps ?? 0) > 0 && <button type="button" className="secondary-btn" onClick={() => setReviewTab('gaps')}>Gaps ({summary?.open_gaps})</button>}
      </NextStep>
      {sources.length === 0 ? <section className="panel upload-panel">
        <div className="panel-heading"><div><h3>Upload the specification</h3><p>PIOS reads DOCX, Excel (XLSX/XLSM), CSV, TXT, or Markdown.</p></div></div>
        <form onSubmit={upload} className="upload-drop"><input id="spec-file" type="file" accept=".docx,.xlsx,.xlsm,.csv,.txt,.md" onChange={event => setSelectedFile(event.target.files?.[0] || null)} /><label htmlFor="spec-file" className="upload-icon"><Upload size={20} /></label><div><b>{selectedFile ? selectedFile.name : 'Choose a specification file'}</b><small>{selectedFile ? `${(selectedFile.size / 1024).toFixed(0)} KB · selected` : 'DOCX, XLSX, CSV, TXT, MD · up to 20 MB'}</small></div><button className="primary-btn" title={selectedFile ? 'Import this file and prepare the document review.' : 'Choose a DOCX, Excel, CSV, TXT, or Markdown file first.'} disabled={!selectedFile}><Upload size={15} />Import and analyze</button></form>
      </section> : <>
        {sources.length > 1 && <div className="analysis-source-toolbar"><div><span className="eyebrow">Current document ({sources.length} uploaded)</span><select aria-label="Analysis source" value={sourceForAnalysis?.id || ''} onChange={event => setAnalysisSourceId(event.target.value)}>{sources.map(source => <option key={source.id} value={source.id}>{source.file_name}</option>)}</select></div></div>}
        <UploadCheckPanel report={report} onRecheck={sourceForAnalysis ? recheckDocument : undefined} />
        {sourceForAnalysis && sources.length > 1 && <VersionImpact key={sourceForAnalysis.id} active={active} sourceId={sourceForAnalysis.id} mutate={mutate} onChanged={refresh} />}
        <div className="review-steps" role="tablist" aria-label="Document review steps">{reviewTabs.map(tab => <button type="button" key={tab.id} data-kind={tab.id} role="tab" title={`Open review step ${tab.step}: ${tab.label}.`} aria-selected={reviewTab === tab.id} className={cx(reviewTab === tab.id && 'active')} onClick={() => setReviewTab(tab.id)}><span className="nav-step">{tab.step}</span>{tab.label}{reviewCounts[tab.id] !== undefined && <span className="count-chip">{reviewCounts[tab.id]}</span>}</button>)}</div>
        <AnalysisTabEditor tab={reviewTab} analysis={analysis} onSave={saveAnalysis} onReview={markAnalysis} onPromote={promoteFinding} />
        <details className="quiet-tools"><summary>More tools (share, download, rebuild, upload new version)</summary><GuideBox {...reviewGuide[reviewTab]} /><ShareBar title={analysisTabTitles[reviewTab]} canShare={canShareTab} onShare={shareCurrentTab} onDownload={downloadCurrentTab} /><div className="editor-actions" style={{ padding: '0 16px 12px' }}><button className="secondary-btn" title="Ask the local adapter for extra rule suggestions. They stay pending until you approve them." onClick={suggestRules} disabled={!analysis}><Sparkles size={14} />Suggest extra rules</button><button className="secondary-btn" title="Re-read the uploaded document and rebuild flows, rules, dependencies, gaps, questions and assumptions. Resolved and promoted findings are kept." onClick={rebuildAnalysis} disabled={!sourceForAnalysis || analysis?.status === 'reviewed'}><RefreshCw size={14} />Rebuild analysis</button></div><ValidationPanel report={report} onRecheck={sourceForAnalysis ? recheckDocument : undefined} onExport={exportExcel} /><details className="panel upload-panel"><summary>Upload a new version of the document</summary><p className="muted-note" style={{ margin: '8px 16px 0' }}>PIOS compares it with the current version: unchanged rules keep their approval and test cases, and you decide what to do with each changed or removed rule.</p><form onSubmit={upload} className="upload-drop"><input id="spec-file" type="file" accept=".docx,.xlsx,.xlsm,.csv,.txt,.md" onChange={event => setSelectedFile(event.target.files?.[0] || null)} /><label htmlFor="spec-file" className="upload-icon"><Upload size={20} /></label><div><b>{selectedFile ? selectedFile.name : 'Choose a specification file'}</b><small>{selectedFile ? `${(selectedFile.size / 1024).toFixed(0)} KB · selected` : 'DOCX, XLSX, CSV, TXT, MD · up to 20 MB'}</small></div><button className="primary-btn" title={selectedFile ? 'Import this file and prepare the document review.' : 'Choose a DOCX, Excel, CSV, TXT, or Markdown file first.'} disabled={!selectedFile}><Upload size={15} />Import and analyze</button></form></details></details>
        <div className="step-nav">
          <button className="secondary-btn" title={reviewIndex === 0 ? 'Return to setup.' : `Open the previous review tab: ${reviewTabs[reviewIndex - 1]?.label}.`} onClick={() => goReview(-1)}>{reviewIndex === 0 ? 'Back to setup' : `Previous: ${reviewTabs[reviewIndex - 1].label}`}</button>
          <button className="primary-btn" title={reviewIndex === reviewTabs.length - 1 ? 'Finish this review path and open Requirements.' : `Open the next review tab: ${reviewTabs[reviewIndex + 1]?.label}.`} onClick={() => goReview(1)}>{reviewIndex === reviewTabs.length - 1 ? 'Continue to requirements' : `Next: ${reviewTabs[reviewIndex + 1].label}`}</button>
        </div>
      </>}
    </>}

    {section === 'requirements' && <>
      <div className="page-heading">
        <div><h2>Requirements</h2><p>Each line PIOS found in the document. Approve the real rules; reject the rest. Only approved rules get test cases.</p></div>
      </div>
      <NextStep summary={summary} screen="requirements" busy={busy} onNavigate={onNavigate} onRunQa={onRunQa}>
        {pendingClearIds.length > 0 && <button type="button" className="approve-btn" disabled={busy} title="You decide: approve every waiting line that reads as a clear, testable rule." onClick={() => bulkRequirements(pendingClearIds, 'approved')}><Check size={13} />Approve {pendingClearIds.length} clear ones</button>}
        {pendingHeadingIds.length > 0 && <button type="button" className="reject-btn" disabled={busy} title="You decide: reject every waiting line that is only a heading or label." onClick={() => bulkRequirements(pendingHeadingIds, 'rejected')}><X size={13} />Reject {pendingHeadingIds.length} headings</button>}
      </NextStep>
      <div className="summary-strip" role="group" aria-label="Filter by status">
        {([['pending', 'Pending review', pendingRequirements], ['approved', 'Approved', approvedRequirements], ['rejected', 'Rejected', requirements.filter(item => item.approval_status === 'rejected').length], ['all', 'All', requirements.length]] as const).map(([value, label, count]) => <button key={value} type="button" className={cx('summary-chip', requirementFilter === value && 'selected', value === 'pending' && 'tone-amber', value === 'approved' && 'tone-green', value === 'rejected' && 'tone-red')} onClick={() => { setRequirementFilter(value); setRequirementPage(0) }}><b>{count}</b><span>{label}</span></button>)}
      </div>
      <section className="panel requirements-panel">
        <div className="scan-toolbar"><input aria-label="Search requirements" placeholder="Search requirements" value={requirementQuery} onChange={event => { setRequirementQuery(event.target.value); setRequirementPage(0) }} /><select aria-label="Requirement kind" value={requirementKind} onChange={event => { setRequirementKind(event.target.value); setRequirementPage(0) }}><option value="all">All kinds</option><option value="clear">Looks clear</option><option value="unclear">Needs a closer read</option><option value="label">Headings</option><option value="duplicate">Duplicates</option></select><select aria-label="Requirement priority" value={requirementPriority} onChange={event => { setRequirementPriority(event.target.value); setRequirementPage(0) }}><option value="all">All priorities</option><option value="P1">P1 billing and access</option><option value="P2">P2 must-have rules</option><option value="P3">P3 other rules</option></select></div>
        {pagedRequirements.length > 0 && (() => {
          const pageIds = pagedRequirements.map(item => item.id)
          const allSelected = pageIds.every(id => selectedReqIds.has(id))
          const picked = [...selectedReqIds]
          return <div className="editor-actions bulk-row">
            <label className="bulk-select-all"><input type="checkbox" checked={allSelected} onChange={event => {
              setSelectedReqIds(current => {
                const next = new Set(current)
                pageIds.forEach(id => event.target.checked ? next.add(id) : next.delete(id))
                return next
              })
            }} /><span>Select page ({pageIds.length})</span></label>
            {picked.length > 0 ? <>
              <button type="button" className="approve-btn" disabled={busy} onClick={() => bulkRequirements(picked, 'approved')}><Check size={13} />Approve selected ({picked.length})</button>
              <button type="button" className="reject-btn" disabled={busy} onClick={() => bulkRequirements(picked, 'rejected')}><X size={13} />Reject selected ({picked.length})</button>
              <button type="button" className="quiet-btn" onClick={() => setSelectedReqIds(new Set())}>Clear</button>
            </> : <>
              <small className="muted-note">This page:</small>
              {pagedRequirements.some(item => item.approval_status !== 'approved') && <button type="button" className="approve-btn" disabled={busy} onClick={() => bulkRequirements(pagedRequirements.filter(item => item.approval_status !== 'approved').map(item => item.id), 'approved')}><Check size={13} />Approve {pagedRequirements.filter(item => item.approval_status !== 'approved').length}</button>}
              {pagedRequirements.some(item => item.approval_status !== 'rejected') && <button type="button" className="reject-btn" disabled={busy} onClick={() => bulkRequirements(pagedRequirements.filter(item => item.approval_status !== 'rejected').map(item => item.id), 'rejected')}><X size={13} />Reject {pagedRequirements.filter(item => item.approval_status !== 'rejected').length}</button>}
            </>}
          </div>
        })()}
        {requirementGroups.length ? <div className="requirement-list">{requirementGroups.map(group => <ScanGroup key={group.key} title={group.key} count={group.items.length}>{group.items.map(item => <RequirementCard key={item.id} item={item} selected={selectedReqIds.has(item.id)} onToggleSelect={() => setSelectedReqIds(current => { const next = new Set(current); next.has(item.id) ? next.delete(item.id) : next.add(item.id); return next })} editing={editingRequirement === item.id} onEdit={() => setEditingRequirement(item.id)} onCancel={() => setEditingRequirement(null)} onSave={saveRequirement} onGenerate={generateOne} />)}</ScanGroup>)}</div> : <div className="empty-inline empty-centered"><FileText size={17} />No requirements match this filter. Upload a specification on Document if the list is empty.</div>}
        <div className="pager"><span>{visibleRequirements.length} shown</span><div className="editor-actions"><button className="secondary-btn" title={requirementPage === 0 ? 'You are already on the first page.' : 'Show the previous 20 requirements.'} disabled={requirementPage === 0} onClick={() => setRequirementPage(page => page - 1)}>Previous page</button><button className="secondary-btn" title={(requirementPage + 1) * pageSize >= visibleRequirements.length ? 'You are already on the last page.' : 'Show the next 20 requirements.'} disabled={(requirementPage + 1) * pageSize >= visibleRequirements.length} onClick={() => setRequirementPage(page => page + 1)}>Next page</button></div></div>
      </section>
      <details className="quiet-tools"><summary>More tools (share, download, Run QA, write test cases)</summary><ShareBar title="Requirements" canShare={canShareTab} onShare={shareCurrentTab} onDownload={downloadCurrentTab} /><div className="editor-actions" style={{ padding: '0 16px 12px' }}><button className="secondary-btn" title="Sort waiting lines and write draft test cases for approved rules. It never approves anything." onClick={onRunQa} disabled={busy || !sources.length}><Sparkles size={14} />Run QA</button>{approvedRequirements > 0 && <button className="secondary-btn" title="Write any missing draft test cases for approved requirements." onClick={generateApproved}><Sparkles size={14} />Write missing test cases</button>}</div><ValidationPanel report={report} onRecheck={refresh} /></details>
      <div className="step-nav">
        <button className="secondary-btn" title="Return to the document review tabs." onClick={() => onNavigate('review')}>Back to document</button>
        <button className="primary-btn" title="Review the draft test cases written for approved requirements." onClick={() => onNavigate('scenarios')}>Continue to test design</button>
      </div>
    </>}

    {section === 'scenarios' && <>
      <div className="page-heading">
        <div><h2>Test design</h2><p>Run QA writes <b>draft test cases</b> for each approved requirement. Approve the ones worth running; approved test cases move to <b>Run Tests</b> and the Excel export. Reject the rest.</p></div>
        <div className="heading-actions"><button className="secondary-btn" title="Optional: run the local Test Design Agent on approved requirements. New draft test cases wait for your review." onClick={runTestDesignAgent}><Sparkles size={14} />Test Design Agent</button></div>
      </div>
      <NextStep summary={summary} screen="scenarios" busy={busy} onNavigate={onNavigate} onRunQa={onRunQa} />
      <div className="summary-strip" role="group" aria-label="Filter by status">
        {([['pending', 'Pending review', cases.filter(item => item.approval_status === 'pending').length], ['approved', 'Approved', cases.filter(item => item.approval_status === 'approved').length], ['all', 'All', cases.filter(item => item.approval_status !== 'rejected').length]] as const).map(([value, label, count]) => <button key={value} type="button" className={cx('summary-chip', caseFilter === value && 'selected', value === 'pending' && 'tone-amber', value === 'approved' && 'tone-green')} onClick={() => { setCaseFilter(value); setCasePage(0) }}><b>{count}</b><span>{label}</span></button>)}
      </div>
      {smokeCase && <section className="panel smoke-panel">
        <div className="panel-heading"><div><h3>Website check</h3><p>Automated browser check. Approve it, allow a QA or UAT URL in Setup, then run it. Production stays blocked.</p></div><span className={cx('status-badge', smokeCase.approval_status === 'approved' ? 'success' : 'warning')}>{statusLabel(smokeCase.approval_status)}</span></div>
        <p className="case-rule">{smokeCase.title}</p>
        <div className="testing-layout">
          <section className="run-panel">
            <label className="field-label" htmlFor="run-env">Allowed test website</label>
            <div className="select-wrap run-select"><select id="run-env" value={selectedEnv} onChange={event => setSelectedEnv(event.target.value)}><option value="">No website allowed yet</option>{allowedEnvs.map(env => <option key={env.id} value={env.id}>{env.name} · {new URL(env.base_url!).host}</option>)}</select><ChevronDown size={14} /></div>
            {allowedEnvs.length ? <div className="target-ready"><span className="env-dot green" /><div><b>Website allowed</b><small>{allowedEnvs.find(env => env.id === selectedEnv)?.base_url}</small></div></div> : <div className="target-blocked"><LockKeyhole size={15} /><span>Go to Setup, add a QA or UAT URL, allow it, and save. Production stays blocked.</span></div>}
            <div className="run-rule"><ShieldCheck size={15} /><span>The check records HTTP status, page title, a screenshot, and a read-only database check when a SQLite path is saved.</span></div>
            <div className="editor-actions">
              {smokeCase.approval_status !== 'approved' && <button className="approve-btn" title="Approve the website check so it can run." onClick={() => saveCase(smokeCase, { approval_status: 'approved' })}><Check size={13} />Approve website check</button>}
              {smokeCase.approval_status === 'approved' && <button className="primary-btn" title="Run the approved website check against the allowed non-production URL." disabled={!selectedEnv} onClick={() => runCase(smokeCase)}><ArrowUpRight size={14} />Run website check</button>}
            </div>
          </section>
          <section className="runs-panel"><div className="panel-heading"><div><h3>Recent evidence</h3><p>Saved results from previous checks</p></div><span className="count-chip push-right">{runs.length}</span></div>{runs.length ? <div className="run-history">{runs.slice(0, 6).map(run => <div className="run-history-item" key={run.id}><div className={cx('run-status', run.status.toLowerCase())}>{run.status === 'PASS' ? <Check size={13} /> : <X size={13} />}</div><div className="run-history-copy"><b>{resultLabel(run.status)} · {run.executed_at ? time(run.executed_at) : 'Time not recorded'}</b><small>{run.evidence.length} evidence items · DB: {run.db_check_result === 'not_configured' ? 'not configured' : 'checked read-only'}</small>{run.screenshot_path && <img className="evidence-thumb" src={`${API}/projects/${active.id}/evidence/${run.evidence.find(item => item.kind === 'screenshot')?.id}/file`} alt="Run screenshot evidence" />}{run.logs && <details className="run-logs"><summary>View runner log</summary><pre>{run.logs}</pre></details>}</div></div>)}</div> : <div className="empty-inline empty-centered">Evidence from the first website check will show here.</div>}</section>
        </div>
      </section>}
      <section className="panel cases-panel"><div className="panel-heading"><div><h3>Draft test cases</h3><p>Grouped by the requirement they test. Only the testing types that apply are kept.</p></div></div>
          <div className="scan-toolbar"><input aria-label="Search test cases" placeholder="Search test cases or requirements" value={caseQuery} onChange={event => { setCaseQuery(event.target.value); setCasePage(0) }} /><select aria-label="Testing type" value={caseType} onChange={event => { setCaseType(event.target.value); setCasePage(0) }}><option value="all">All testing types</option>{Object.entries(scenarioTypeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select><select aria-label="Priority" value={casePriority} onChange={event => { setCasePriority(event.target.value); setCasePage(0) }}><option value="all">All priorities</option><option value="P1">P1</option><option value="P2">P2</option><option value="P3">P3</option></select></div>
          {pagedCaseGroups.length > 0 && (() => {
            const pageItems = pagedCaseGroups.flatMap(g => g.items)
            const pageIds = pageItems.map(item => item.id)
            const allSelected = pageIds.every(id => selectedCaseIds.has(id))
            const picked = [...selectedCaseIds]
            return <div className="editor-actions bulk-row">
              <label className="bulk-select-all"><input type="checkbox" checked={allSelected} onChange={event => {
                setSelectedCaseIds(current => {
                  const next = new Set(current)
                  pageIds.forEach(id => event.target.checked ? next.add(id) : next.delete(id))
                  return next
                })
              }} /><span>Select page ({pageIds.length})</span></label>
              {picked.length > 0 ? <>
                <button type="button" className="approve-btn" disabled={busy} onClick={() => bulkCases(picked, 'approved')}><Check size={13} />Approve selected ({picked.length})</button>
                <button type="button" className="reject-btn" disabled={busy} onClick={() => bulkCases(picked, 'rejected')}><X size={13} />Reject selected ({picked.length})</button>
                <button type="button" className="quiet-btn" onClick={() => setSelectedCaseIds(new Set())}>Clear</button>
              </> : <>
                <small className="muted-note">This page:</small>
                {pageItems.some(item => item.approval_status !== 'approved') && <button type="button" className="approve-btn" disabled={busy} onClick={() => bulkCases(pageItems.filter(item => item.approval_status !== 'approved').map(item => item.id), 'approved')}><Check size={13} />Approve {pageItems.filter(item => item.approval_status !== 'approved').length}</button>}
                {pageItems.some(item => item.approval_status !== 'rejected') && <button type="button" className="reject-btn" disabled={busy} onClick={() => bulkCases(pageItems.filter(item => item.approval_status !== 'rejected').map(item => item.id), 'rejected')}><X size={13} />Reject {pageItems.filter(item => item.approval_status !== 'rejected').length}</button>}
              </>}
            </div>
          })()}
          {pagedCaseGroups.length ? <div className="case-list">{pagedCaseGroups.map(group => <ScanGroup key={group.key} title={group.items[0]?.details?.trace?.requirement_text || group.items[0]?.title || 'Requirement'} count={group.items.length}><TypeChips types={[...new Set(group.items.map(item => item.scenario_type))]} />{group.items.map(item => <ScenarioCard key={item.id} item={item} projectId={active.id} selected={selectedCaseIds.has(item.id)} onToggleSelect={() => setSelectedCaseIds(current => { const next = new Set(current); next.has(item.id) ? next.delete(item.id) : next.add(item.id); return next })} editing={editingCase === item.id} selectedEnv={selectedEnv} onEdit={() => setEditingCase(item.id)} onCancel={() => setEditingCase(null)} onSave={saveCase} onRun={runCase} onLoaded={full => setCases(current => current.map(entry => entry.id === full.id ? { ...entry, ...full } : entry))} />)}</ScanGroup>)}</div> : <div className="empty-inline empty-centered">No test cases match this filter. Approve a requirement, then run QA to write draft test cases.</div>}
          <div className="pager"><span>{caseGroups.length} requirements · {visibleCases.length} test cases</span><div className="editor-actions"><button className="secondary-btn" title={casePage === 0 ? 'You are already on the first page.' : 'Show the previous requirements.'} disabled={casePage === 0} onClick={() => setCasePage(page => page - 1)}>Previous page</button><button className="secondary-btn" title={(casePage + 1) * casePageSize >= caseGroups.length ? 'You are already on the last page.' : 'Show the next requirements.'} disabled={(casePage + 1) * casePageSize >= caseGroups.length} onClick={() => setCasePage(page => page + 1)}>Next page</button></div></div>
        </section>
      <details className="quiet-tools"><summary>Share, download, or export</summary>
        <ShareBar title="Draft test cases" canShare={canShareTab} onShare={shareCurrentTab} onDownload={downloadCurrentTab} />
        <div className="editor-actions" style={{ padding: '0 16px 12px' }}><button className="secondary-btn" title="Download one Excel sheet with approved test cases and numbered steps." onClick={exportExcel}>Export Excel</button></div>
      </details>
      <div className="step-nav">
        <button className="secondary-btn" title="Return to the requirement list." onClick={() => onNavigate('requirements')}>Back to requirements</button>
        <button className="primary-btn" title="Run the approved test cases and record results." onClick={() => onNavigate('cases')}>Continue to execution</button>
      </div>
    </>}
  </>
}

function GuideBox({ what, how, next }: { what: string; how: string; next: string }) {
  return <section className="guide-box">
    <div><span>What this is</span><p>{what}</p></div>
    <div><span>How to use it</span><p>{how}</p></div>
    <div><span>What next</span><p>{next}</p></div>
  </section>
}

function ShareBar({ title, canShare, onShare, onDownload }: { title: string; canShare: boolean; onShare: () => void; onDownload: () => void }) {
  return <div className="analysis-actions" aria-label={`Share or download ${title}`}><span><Share2 size={14} />This step: <b>{title}</b></span><div><button type="button" className="secondary-btn" title={`Share or copy ${title}.`} onClick={onShare} disabled={!canShare} aria-label={`Share ${title}`}><Share2 size={13} />Share</button><button type="button" className="secondary-btn" title={`Download ${title} as a Markdown file.`} onClick={onDownload} disabled={!canShare} aria-label={`Download ${title}`}><ArrowDownToLine size={13} />Download .md</button></div></div>
}

function AnalysisTabEditor({ tab, analysis, onSave, onReview, onPromote }: { tab: ReviewTab; analysis: SourceAnalysis | null; onSave: (analysis: SourceAnalysis, message: string) => Promise<void>; onReview: (status: 'draft' | 'reviewed') => Promise<void>; onPromote: (section: AnalysisSection, index: number, item: AnalysisItem) => Promise<void> }) {
  const [draft, setDraft] = useState<SourceAnalysis | null>(analysis)
  const [editingKey, setEditingKey] = useState<string | null>(null)
  const [expandedKey, setExpandedKey] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | 'open' | 'resolved'>('all')
  useEffect(() => { setDraft(analysis) }, [analysis])
  useEffect(() => { setExpandedKey(null); setSearch('') }, [tab])
  if (!draft) return <section className="panel analysis-empty"><div className="section-icon"><FileText size={17} /></div><h3>No analysis saved for this document yet</h3><p>Upload a specification above. PIOS will then show the first reading here.</p></section>
  const current = { ...draft, gaps: draft.gaps || [] }
  const section: AnalysisSection = tab === 'understanding' ? 'flows' : tab
  function updateItem(index: number, item: AnalysisItem) {
    setDraft(value => value ? { ...value, gaps: value.gaps || [], [section]: (value[section] || []).map((entry, entryIndex) => entryIndex === index ? item : entry) } : value)
  }
  async function toggleStatus(index: number, item: AnalysisItem) {
    const nextStatus = (item.status || 'open') === 'open' ? 'resolved' : 'open'
    const updated = { ...current, [section]: (current[section] || []).map((entry, entryIndex) => entryIndex === index ? { ...entry, status: nextStatus, resolved_at: nextStatus === 'open' ? null : new Date().toISOString() } : entry) }
    setDraft(updated)
    await onSave(updated, nextStatus === 'resolved' ? 'Finding marked resolved.' : 'Finding reopened.')
  }
  const allItems = current[section] || []
  const openCount = allItems.filter(item => (item.status || 'open') === 'open').length
  const visibleEntries = allItems
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => statusFilter === 'all' ? true : statusFilter === 'open' ? (item.status || 'open') === 'open' : (item.status || 'open') !== 'open')
    .filter(({ item }) => !search.trim() || `${item.title} ${item.description} ${item.source_refs.join(' ')}`.toLowerCase().includes(search.trim().toLowerCase()))
  return <section className="panel analysis-panel">
    <div className="panel-heading"><div><h3>{analysisTabTitles[tab]}</h3><p>{openCount} of {allItems.length} open · {allItems.length - openCount} settled (resolved, accepted, mitigated or out of scope). Click any item to read or edit its details.</p></div><span className={cx('analysis-status push-right', current.status === 'reviewed' ? 'ready' : 'waiting')}>{current.status === 'reviewed' ? 'Review complete' : 'Review in progress'}</span></div>
    {tab === 'understanding' && <div className="profile-details" style={{ paddingBottom: 8 }}>
      <label className="field-label">Document summary</label>
      <textarea rows={3} value={current.summary} onChange={event => setDraft({ ...current, summary: event.target.value })} />
      <details className="quiet-note"><summary>Review note{current.analysis_note ? ' (added)' : ''}</summary><textarea rows={2} value={current.analysis_note} onChange={event => setDraft({ ...current, analysis_note: event.target.value })} placeholder="Optional note for your team" /></details>
    </div>}
    <div className="editor-actions" style={{ padding: '0 20px 12px', flexWrap: 'wrap', gap: 8 }}>
      <button className="primary-btn" title="Save the edits on this review tab." onClick={() => onSave(current, 'Saved.')}>Save</button>
      <button className="secondary-btn" title="Add a missing finding to this tab." onClick={() => { if (statusFilter === 'resolved') setStatusFilter('open'); setDraft({ ...current, [section]: [emptyItem(), ...(current[section] || [])] }); setEditingKey(`${section}-0`); setExpandedKey(`${section}-0`) }}><Plus size={13} />Add</button>
      {current.status !== 'reviewed' ? <button className="approve-btn" title="Mark all review tabs complete after you have read them." onClick={() => onReview('reviewed')}><Check size={13} />Mark complete</button> : <button className="secondary-btn" title="Reopen the document review if a finding needs another edit." onClick={() => onReview('draft')}>Reopen</button>}
      <input className="finding-search" aria-label="Filter items" placeholder="Filter by module or keyword…" value={search} onChange={event => setSearch(event.target.value)} />
      <div className="filter-group push-right"><button type="button" className={cx(statusFilter === 'all' && 'selected')} onClick={() => setStatusFilter('all')}>All ({allItems.length})</button><button type="button" className={cx(statusFilter === 'open' && 'selected')} onClick={() => setStatusFilter('open')}>Open ({openCount})</button><button type="button" className={cx(statusFilter === 'resolved' && 'selected')} onClick={() => setStatusFilter('resolved')}>Resolved ({allItems.length - openCount})</button></div>
    </div>
    <div className="finding-list">{visibleEntries.length ? visibleEntries.map(({ item, index }) => {
      const key = `${section}-${index}`
      const isEditing = editingKey === key
      const isOpen = isEditing || expandedKey === key
      const cleanTitle = (item.title || '').replace(/…$/, '').trim()
      const cleanDesc = (item.description || '').trim()
      const isDupDesc = !cleanDesc || cleanDesc === cleanTitle || (cleanTitle.length >= 20 && cleanDesc.startsWith(cleanTitle))
      const headingText = isDupDesc ? (cleanDesc || cleanTitle || 'Untitled finding') : (item.title || 'Untitled finding')
      const showResolutionNote = Boolean(item.resolution_note && !(item.promoted_requirement_id && item.resolution_note.toLowerCase().includes('promoted')))
      return <article className={cx('finding-row', isOpen && 'is-open')} key={key}>
        <button type="button" className="finding-row-head" aria-expanded={isOpen} onClick={() => setExpandedKey(currentKey => currentKey === key ? null : key)}>
          <span className="finding-num">{index + 1}</span>
          <span className="finding-title">{headingText}</span>
          <span className="finding-pills">
            {item.severity && <span className={`analysis-severity ${item.severity}`}>{severityLabel(item.severity)}</span>}
            <span className={`analysis-basis ${item.basis}`}>{basisLabel(item.basis)}</span>
            <span className={cx('status-badge', (item.status || 'open') === 'open' ? 'warning' : 'success')}>{findingStatusLabel(item.status)}</span>
          </span>
        </button>
        {isOpen && <div className="finding-row-body">
          {isEditing ? <div className="editor-form">
            <label>Title<input value={item.title} onChange={event => updateItem(index, { ...item, title: event.target.value })} /></label>
            <label>Description<textarea rows={4} value={item.description} onChange={event => updateItem(index, { ...item, description: event.target.value })} /></label>
            <label>Source references<input value={item.source_refs.join('; ')} onChange={event => updateItem(index, { ...item, source_refs: event.target.value.split(';').map(value => value.trim()).filter(Boolean) })} /></label>
            <label>Basis<select value={item.basis} onChange={event => updateItem(index, { ...item, basis: event.target.value as AnalysisItem['basis'] })}><option value="explicit">From the document</option><option value="inferred">QA finding</option></select></label>
            <label>Status<select value={item.status || 'open'} onChange={event => updateItem(index, { ...item, status: event.target.value as AnalysisItem['status'] })}><option value="open">Open</option><option value="resolved">Resolved</option><option value="accepted">Accepted</option><option value="mitigated">Mitigated</option><option value="out_of_scope">Out of scope</option></select></label>
            <label>Resolution note<textarea rows={2} value={item.resolution_note || ''} onChange={event => updateItem(index, { ...item, resolution_note: event.target.value })} placeholder="Decision, owner, or how this was cleared" /></label>
            <div className="editor-actions"><button className="primary-btn" onClick={() => setEditingKey(null)}>Done</button><button className="reject-btn" onClick={() => { setDraft({ ...current, [section]: current[section].filter((_, entryIndex) => entryIndex !== index) }); setEditingKey(null); setExpandedKey(null) }}><X size={13} />Remove</button></div>
          </div> : <>
            {!isDupDesc && <p className="finding-desc">{cleanDesc}</p>}
            <FindingDetail item={item} />
            {showResolutionNote && <p className="review-reason">Resolution: {item.resolution_note}</p>}
            {item.promoted_requirement_id && <p className="review-reason">Added to Requirements (pending review).</p>}
            {item.source_refs.length > 0 && <div className="analysis-refs">{item.source_refs.map(ref => <span className="tiny-tag" key={ref}><FileText size={11} />{ref}</span>)}</div>}
            <div className="editor-actions" style={{ marginTop: 10 }}>
              <button type="button" className="secondary-btn" onClick={() => toggleStatus(index, item)}>{(item.status || 'open') === 'open' ? 'Mark resolved' : 'Reopen'}</button>
              <button type="button" className="secondary-btn" onClick={() => setEditingKey(key)}><Pencil size={13} />Edit</button>
              {!item.promoted_requirement_id && tab !== 'understanding' && <button type="button" className="quiet-btn" onClick={() => onPromote(section, index, item)}>Add to requirements</button>}
            </div>
          </>}
        </div>}
      </article>
    }) : <div className="empty-inline">{allItems.length ? 'No items match this filter. Choose All to see every item.' : 'Nothing was found in the document for this tab. If you know of one, add it with the Add button above.'}</div>}</div>
  </section>
}

function RequirementCard({ item, selected, onToggleSelect, editing, onEdit, onCancel, onSave, onGenerate }: { item: Requirement; selected: boolean; onToggleSelect: () => void; editing: boolean; onEdit: () => void; onCancel: () => void; onSave: (item: Requirement, updates: Partial<Requirement> & { approval_status?: string }) => Promise<void>; onGenerate: (item: Requirement) => Promise<void> }) {
  const [rule, setRule] = useState(item.rule_text); const [actors, setActors] = useState(item.actors.join(', ')); const [category, setCategory] = useState(item.category)
  useEffect(() => { setRule(item.rule_text); setActors(item.actors.join(', ')); setCategory(item.category) }, [item])
  return <article className={cx('requirement-card scan-row', `row-${item.approval_status}`, selected && 'is-selected')}>
    <div className="row-lead"><input type="checkbox" className="row-check" aria-label="Select requirement" checked={selected} onChange={onToggleSelect} /><PriorityBadge value={item.priority} /></div>
    <div>
      {editing ? <div className="editor-form"><label>Requirement text<textarea rows={4} value={rule} onChange={event => setRule(event.target.value)} /></label><label>Actors<input value={actors} onChange={event => setActors(event.target.value)} /></label><label>Category<input value={category} onChange={event => setCategory(event.target.value)} /></label><div className="editor-actions"><button className="primary-btn" title="Save the edited requirement text." onClick={() => onSave(item, { rule_text: rule, actors: actors.split(',').map(value => value.trim()).filter(Boolean), category })}>Save edits</button><button className="quiet-btn" title="Discard the unsaved edits." onClick={onCancel}>Cancel</button></div></div> : <><ClampText text={item.rule_text} />{item.approval_status === 'pending' && item.review_kind === 'unclear' && item.review_reason && <p className="review-reason">{item.review_reason}</p>}</>}
      <div className="requirement-meta">
        {item.approval_status !== 'pending' && <span className={cx('status-badge', item.approval_status === 'approved' ? 'success' : 'danger')}>{statusLabel(item.approval_status)}</span>}
        {item.approval_status === 'pending' && item.review_kind && kindLabels[item.review_kind] && <span className={cx('kind-chip', kindLabels[item.review_kind].className)}>{kindLabels[item.review_kind].label}</span>}
        {item.category === 'duplicate' && <span className="kind-chip kind-label">Duplicate of another approved line</span>}
        {item.provenance !== 'imported' && <span className="tiny-tag">{provenanceLabel(item.provenance)}</span>}
        {item.actors.length > 0 && <span className="meta-text">{item.actors.join(', ')}</span>}
        {item.page_ref && <span className="meta-text"><FileText size={11} />{item.page_ref}</span>}
      </div>
    </div>
    <div className="scan-actions"><button className="secondary-btn" title="Edit this requirement if the wording is wrong or incomplete." onClick={onEdit}><Pencil size={13} />Edit</button>{item.approval_status !== 'approved' && <button className="approve-btn" title="Approve this line as a real requirement." onClick={() => onSave(item, { approval_status: 'approved' })}><Check size={13} />Approve</button>}{item.approval_status !== 'rejected' && <button className="reject-btn" title="Reject this line if it is not a requirement." onClick={() => onSave(item, { approval_status: 'rejected' })}><X size={13} />Reject</button>}{item.approval_status === 'approved' && <button className="secondary-btn" title="Write draft test cases for this requirement." onClick={() => onGenerate(item)}><Sparkles size={13} />Generate</button>}</div>
  </article>
}

function ScenarioCard({ item, projectId, selected, onToggleSelect, editing, selectedEnv, onEdit, onCancel, onSave, onRun, onLoaded }: { item: TestCase; projectId: string; selected: boolean; onToggleSelect: () => void; editing: boolean; selectedEnv: string; onEdit: () => void; onCancel: () => void; onSave: (item: TestCase, updates: Record<string, unknown>) => Promise<void>; onRun: (item: TestCase) => Promise<void>; onLoaded: (item: TestCase) => void }) {
  const [full, setFull] = useState(item)
  const [title, setTitle] = useState(item.title); const [steps, setSteps] = useState(item.steps.join('\n')); const [expected, setExpected] = useState(item.expected_result)
  const [loadingSteps, setLoadingSteps] = useState(false)
  useEffect(() => {
    setFull(current => current.id === item.id && current.steps.length && !item.steps.length ? { ...item, steps: current.steps, details: current.details || item.details } : item)
    setTitle(item.title); setSteps(item.steps.join('\n')); setExpected(item.expected_result)
  }, [item])
  async function loadFull() {
    if (full.steps.length) return full
    setLoadingSteps(true)
    try {
      const loaded = await request<TestCase>(`/projects/${projectId}/test-cases/${item.id}`)
      setFull(loaded); setSteps(loaded.steps.join('\n')); onLoaded(loaded)
      return loaded
    } finally { setLoadingSteps(false) }
  }
  const visibleSteps = full.steps.length ? full.steps : (full.details?.steps || []).map(step => step.action)
  return <article className={cx('case-row scan-row', `row-${item.approval_status}`, selected && 'is-selected')}><div className="row-lead"><input type="checkbox" className="row-check" aria-label="Select test case" checked={selected} onChange={onToggleSelect} /><PriorityBadge value={item.priority} /></div><div className="case-content"><div className="case-title-row"><b className="short-id" title={item.display_id || item.title}>{shortCaseId(item.display_id, scenarioTypeLabel(item.scenario_type))}</b><span className={`tiny-tag type-tag type-${item.scenario_type}`}>{scenarioTypeLabel(item.scenario_type)}</span>{item.eligibility === 'AUTO' && <span className="tiny-tag">Website check</span>}<span className={cx('state-chip', `state-${item.approval_status}`)}>{item.approval_status === 'approved' ? 'Approved · in Run Tests' : statusLabel(item.approval_status)}</span></div>
    {editing ? <div className="editor-form"><label>Title<input value={title} onChange={event => setTitle(event.target.value)} /></label><label>Steps, one per line<textarea rows={4} value={steps} onChange={event => setSteps(event.target.value)} /></label><label>Expected result<textarea rows={3} value={expected} onChange={event => setExpected(event.target.value)} /></label><div className="editor-actions"><button className="primary-btn" title="Save the edited steps and expected result." onClick={() => onSave(full, { title, steps: steps.split('\n').filter(Boolean), expected_result: expected })}>Save edits</button><button className="quiet-btn" title="Discard the unsaved edits." onClick={onCancel}>Cancel</button></div></div> : <><b className="tc-title">{item.title}</b><small className="tc-expected">Expected: {item.expected_result}</small><details onToggle={event => { if (event.currentTarget.open) loadFull().catch(() => {}) }}><summary title="Show the numbered steps for this test case.">Numbered steps ({item.step_count ?? visibleSteps.length})</summary>{loadingSteps ? <p>Loading steps…</p> : <NumberedList items={visibleSteps} empty="No steps yet." />}</details></>}
  </div><div className="scan-actions"><button className="secondary-btn" title="Edit this test case title, steps, or expected result." onClick={() => { loadFull().then(() => onEdit()).catch(() => onEdit()) }}><Pencil size={13} />Edit</button>{item.approval_status !== 'approved' && <button className="approve-btn" title="Approve this test case so it moves to Run Tests and the export." onClick={() => onSave(item, { approval_status: 'approved' })}><Check size={13} />Approve</button>}{item.eligibility === 'AUTO' && item.approval_status === 'approved' && selectedEnv && <button className="primary-btn" title="Run a safe website check against the allowed non-production URL." onClick={() => onRun(item)}><ArrowUpRight size={14} />Run test</button>}{item.approval_status !== 'rejected' && <button className="reject-btn" title="Reject this test case." onClick={() => onSave(item, { approval_status: 'rejected' })}><X size={13} />Reject</button>}</div></article>
}
