import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { AlertTriangle, ArrowRight, BarChart3, Bot, Bug, CheckCircle2, ChevronDown, ClipboardList, Clock, FileSearch, FileText, FlaskConical, FolderOpen, Lightbulb, LockKeyhole, Pencil, Play, Plus, ShieldCheck, Target, TrendingUp, X, Zap } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { request } from '../lib/api'
import { activityKind, groupActivity, releaseState, timeAgo } from '../lib/activity'
import type { Audit, DashboardProjectDetail, Project, ProjectProfile, ProjectSummary, TestingPath, TrendDay } from '../lib/types'
import { cx, hydrateProfile, profileDefaults, testingPath } from '../lib/ui'
import type { Screen } from './Shell'
import { LoadingPanel } from './Scan'
import { ProjectPath } from './ProjectPath'
import { bugLine, openUatWith } from './uat/types'
import type { UatFilter, UatRound } from './uat/types'
import { UatRoles } from './uat/UatRoles'
import { UatOverallCard, useUatOverall } from './uat/UatOverall'

const ACTIVITY_LIMIT = 40

type FindingsSummary = {
  counts: { open: number; defect: number; improvement: number; question: number; not_issue: number }
  explore_to_confirm?: number
}

const ALL_PROJECTS = '__all__'

const pathChoices: { id: TestingPath; title: string; detail: string }[] = [
  { id: 'document', title: 'Yes, I have a document', detail: 'Upload it → approve requirements → approve test cases → run them (by hand or as flows) → Release.' },
  { id: 'existing_app', title: 'No, test the app as it is', detail: 'Add the website → let the Explorer map it → describe end-to-end flows → run them → Release.' },
]

const activityIcons: Record<string, { icon: LucideIcon; tone: string }> = {
  run: { icon: Play, tone: 'violet' },
  document: { icon: FileSearch, tone: 'blue' },
  decision: { icon: CheckCircle2, tone: 'green' },
  agent: { icon: Bot, tone: 'amber' },
  project: { icon: FolderOpen, tone: 'blue' },
}

const pct = (part: number, whole: number) => whole > 0 ? Math.round((part / whole) * 100) : null
const num = (value: number) => value.toLocaleString('en-US')

/** Quality score = average of the parts that can be measured yet. Shown with its breakdown. */
function qualityScore(summary: ProjectSummary, detail: DashboardProjectDetail | null) {
  const exec = summary.execution
  const ran = exec.total - exec.not_run
  const parts = [
    { label: 'Requirements decided', value: pct(summary.requirements.approved + summary.requirements.rejected, summary.requirements.total) },
    { label: 'Draft test cases decided', value: pct(summary.scenarios.total - summary.scenarios.pending, summary.scenarios.total) },
    { label: 'Approved requirements with tests', value: detail ? pct(detail.coverage.with_test_cases, detail.coverage.approved_requirements) : null },
    { label: 'Approved tests run', value: pct(ran, exec.total) },
    { label: 'Runs passed', value: pct(exec.passed, ran) },
  ]
  const known = parts.filter(part => part.value !== null) as { label: string; value: number }[]
  const score = known.length ? Math.round(known.reduce((sum, part) => sum + part.value, 0) / known.length) : null
  return { score, parts }
}

export function Overview({ active, projects, projectsReady, creating, setCreating, onSelectProject, busy, summary, suggestions, dataVersion, mutate, refreshProjects, onNavigate, onRunQa }: {
  active: Project | null; projects: Project[]; projectsReady: boolean; busy: boolean
  creating: boolean
  setCreating: (open: boolean) => void
  onSelectProject: (id: string) => void
  summary: ProjectSummary | null
  suggestions: number
  onRunQa: () => void
  dataVersion: number
  mutate: <T>(work: () => Promise<T>, message: string, after?: (result: T) => void) => Promise<void>
  refreshProjects: (keepId?: string) => Promise<void>
  onNavigate: (screen: Screen) => void
}) {
  const [name, setName] = useState(''); const [description, setDescription] = useState(''); const [repoPath, setRepoPath] = useState('')
  const [createProfile] = useState<ProjectProfile>(profileDefaults)
  const [createPath, setCreatePath] = useState<TestingPath | null>(null)
  const [audit, setAudit] = useState<Audit[]>([])
  const [detail, setDetail] = useState<DashboardProjectDetail | null>(null)
  const [explored, setExplored] = useState<{ explored_at: string | null; screens: unknown[] } | null>(null)
  const [findingsSummary, setFindingsSummary] = useState<FindingsSummary | null>(null)
  const [uat, setUat] = useState<{ projectId: string; rounds: UatRound[] } | null>(null)
  const findingsOpen = findingsSummary?.counts.open ?? null
  const overall = useUatOverall(uat && uat.projectId === active?.id ? uat.projectId : '', uat)?.overall

  const load = useCallback(async () => {
    if (!active) { setAudit([]); setDetail(null); setExplored(null); setFindingsSummary(null); setUat(null); return }
    const [auditRows, detailRow, context, findings, rounds] = await Promise.all([
      request<Audit[]>(`/projects/${active.id}/audit`).catch(() => [] as Audit[]),
      request<DashboardProjectDetail>(`/dashboard/projects/${active.id}`).catch(() => null),
      request<{ explored_at: string | null; screens: unknown[] }>(`/projects/${active.id}/scenario-plans/context`).catch(() => null),
      request<FindingsSummary>(`/projects/${active.id}/findings`).catch(() => null),
      request<UatRound[]>(`/projects/${active.id}/uat`).catch(() => [] as UatRound[]),
    ])
    setUat(rounds[0] ? { projectId: active.id, rounds } : null)
    setAudit(auditRows.slice(0, ACTIVITY_LIMIT)); setDetail(detailRow); setExplored(context); setFindingsSummary(findings)
  }, [active])

  useEffect(() => { load().catch(() => {}) }, [load, dataVersion, summary])

  async function createProject(event: FormEvent) {
    event.preventDefault()
    if (!name.trim() || !createPath) return
    await mutate(() => request<Project>('/projects', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, description, repo_path: repoPath || null, profile: { ...createProfile, testing_path: createPath } }) }), 'Project created. Your data is saved locally.', async project => { await refreshProjects(project.id); setCreating(false); setName(''); setDescription(''); setRepoPath(''); setCreatePath(null) })
  }

  async function switchPath(path: TestingPath, then?: Screen) {
    if (!active) return
    await mutate(() => request<Project>(`/projects/${active.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile: { ...hydrateProfile(active.profile), testing_path: path } }) }),
      path === 'document' ? 'Switched to the document path.' : 'Switched to Explore → Flows.',
      async () => { await refreshProjects(active.id); if (then) onNavigate(then) })
  }

  const createOpen = projectsReady && (!active || creating)
  const live = projects.filter(project => project.status !== 'Archived')
  const archived = projects.filter(project => project.status === 'Archived')

  return <div className="nb-dash">
    <div className="nb-head nb-head-slim">
      <label className="nb-project nb-project-slim" title="Switch project">
        <FolderOpen size={15} />
        <span className="nb-project-name">{active?.name || (projectsReady ? 'Choose a project' : 'Loading…')}</span>
        <ChevronDown size={14} />
        <select aria-label="Switch project" value={active?.id || ''} onChange={event => event.target.value === ALL_PROJECTS ? onNavigate('dashboard') : onSelectProject(event.target.value)}>
          {!active && <option value="">Choose a project</option>}
          {live.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
          {archived.length > 0 && <optgroup label="Archived">{archived.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</optgroup>}
          {projects.length > 1 && <option value={ALL_PROJECTS}>All projects overview…</option>}
        </select>
      </label>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        {active && <button type="button" className="secondary-btn" aria-label="Edit project" title="Edit project name, description, and settings" onClick={() => onNavigate('setup')}>
          <Pencil size={14} />
          <span>Edit project</span>
        </button>}
        <button type="button" className="nb-add-project" aria-label="Add project" title="Add a new project" onClick={() => setCreating(true)}>
          <Plus size={16} />
          <span>New project</span>
        </button>
      </div>
    </div>

    {createOpen && <section className="nb-card create-panel">
      <div className="nb-card-head"><h3><Plus size={16} />{active ? 'Add another project' : 'Create your first project'}</h3>{active && <button className="icon-btn" aria-label="Close form" onClick={() => setCreating(false)}><X size={17} /></button>}</div>
      <form className="form-grid" onSubmit={createProject}>
        <label>Project name <input required maxLength={200} value={name} onChange={event => setName(event.target.value)} placeholder="e.g. Policy Portal" /></label>
        <label>Repository path <input value={repoPath} onChange={event => setRepoPath(event.target.value)} placeholder="Optional local folder path" /></label>
        <label className="span-two">Description <textarea rows={2} value={description} onChange={event => setDescription(event.target.value)} placeholder="What does this project do?" /></label>
        <fieldset className="span-two path-choice">
          <legend>Do you have a product document for this app?</legend>
          {pathChoices.map(choice => <label key={choice.id} className={cx('path-choice-card', createPath === choice.id && 'selected')}>
            <input type="radio" name="testing-path" checked={createPath === choice.id} onChange={() => setCreatePath(choice.id)} />
            <span><b>{choice.title}</b><small>{choice.detail}</small></span>
          </label>)}
          <small className="form-hint">You can switch later from the Dashboard. Nothing is lost.</small>
        </fieldset>
        <div className="form-actions span-two"><span className="form-hint"><LockKeyhole size={14} />Saved on this computer. Secrets never go in the profile.</span><button className="primary-btn" disabled={busy || !name.trim() || !createPath}><Plus size={16} />Create project</button></div>
      </form>
    </section>}

    {active && !creating && summary && <ProjectPath project={active} summary={summary} path={testingPath(active, summary)} busy={busy}
      exploredAt={explored?.explored_at ?? null} screensKnown={explored?.screens.length ?? 0} flows={detail?.flows} findingsOpen={findingsOpen}
      onNavigate={onNavigate} onRunQa={onRunQa} onSwitchPath={(path, then) => void switchPath(path, then)} />}
    {active && !creating && !summary && <LoadingPanel title="Loading project status" detail="Reading the saved counts." />}
    {active && !creating && summary && uat?.projectId === active.id && overall && overall.total > 0 && <UatOverallCard overall={overall}
      onOpen={coverModule => { openUatWith({ round: overall.rounds[overall.rounds.length - 1].id, overall: true, coverModule }); onNavigate('uat') }} />}
    {active && !creating && summary && uat?.projectId === active.id && <UatCard key={active.id} rounds={uat.rounds} onNavigate={onNavigate} />}
    {active && !creating && summary && <Body summary={summary} detail={detail} audit={audit} suggestions={suggestions} explored={explored} findingsSummary={findingsSummary} onNavigate={onNavigate} />}
  </div>
}

function Body({ summary, detail, audit, suggestions, explored, findingsSummary, onNavigate }: { summary: ProjectSummary; detail: DashboardProjectDetail | null; audit: Audit[]; suggestions: number; explored: { explored_at: string | null; screens: unknown[] } | null; findingsSummary: FindingsSummary | null; onNavigate: (screen: Screen) => void }) {
  const exec = summary.execution
  const ran = exec.total - exec.not_run
  const defects = exec.failed + exec.blocked
  const { score, parts } = qualityScore(summary, detail)
  const flows = detail?.flows
  const release = releaseState(summary, exec, flows)
  const trend = detail?.trend ?? []
  const runs30 = trend.reduce((sum, day) => sum + day.passed + day.failed + day.blocked + day.skipped + (day.not_verified || 0), 0)
  const activity = groupActivity(audit, ACTIVITY_LIMIT).slice(0, 4)
  const coverage = detail ? pct(detail.coverage.with_test_cases, detail.coverage.approved_requirements) : null
  const risks = detail?.open_risks ?? 0

  const insights: { icon: LucideIcon; tone: string; text: string; screen: Screen }[] = [
    ...(flows?.failed ? [{ icon: Bug, tone: 'red', text: `${num(flows.failed)} of ${num(flows.approved)} end-to-end flows failed in their latest run`, screen: 'flows' as Screen }] : []),
    ...(flows?.not_verified ? [{ icon: Target, tone: 'amber', text: `${num(flows.not_verified)} of ${num(flows.approved)} end-to-end flows have checks PIOS could not verify`, screen: 'flows' as Screen }] : []),
    ...(flows && flows.approved > 0 && flows.passed === flows.approved ? [{ icon: CheckCircle2, tone: 'green', text: `All ${num(flows.approved)} end-to-end flows passed in their latest run`, screen: 'flows' as Screen }] : []),
    ...(exec.not_verified ? [{ icon: Target, tone: 'amber', text: `${num(exec.not_verified)} of ${num(exec.total)} runs are not verified: their checks have no defined expected result`, screen: 'cases' as Screen }] : []),
    ...(summary.qa?.review_count ? [{ icon: AlertTriangle, tone: 'amber', text: `${num(summary.qa.review_count)} requirements need clarification`, screen: 'requirements' as Screen }] : []),
    ...(coverage !== null && detail ? [{ icon: TrendingUp, tone: 'green', text: `${num(detail.coverage.with_test_cases)} of ${num(detail.coverage.approved_requirements)} approved requirements have approved tests (${coverage}%)`, screen: 'release' as Screen }] : []),
    ...(defects ? [{ icon: Bug, tone: 'red', text: `${num(defects)} of ${num(ran)} run test cases failed or were blocked`, screen: 'cases' as Screen }] : []),
    ...(summary.analysis_status !== 'reviewed' && summary.open_questions + summary.open_gaps > 0 ? [{ icon: FileSearch, tone: 'amber', text: `${summary.open_questions} open questions and ${summary.open_gaps} gaps in the document`, screen: 'review' as Screen }] : []),
    ...(suggestions ? [{ icon: Bot, tone: 'violet', text: `${num(suggestions)} agent suggestions waiting for review`, screen: 'agents' as Screen }] : []),
  ].slice(0, 4)

  return <>
    <div className="nb-row nb-row-main">
      <section className="nb-card nb-quality">
        <div className="nb-card-head">
          <h3><BarChart3 size={17} className="nb-head-icon tone-violet" />Project Quality Overview</h3>
          <span className={`nb-chip${runs30 ? '' : ' is-idle'}`} title="Runs recorded in the last 30 days"><Clock size={13} />{runs30 ? `${num(runs30)} runs · last 30 days` : 'No runs in 30 days'}</span>
        </div>
        <div className="nb-quality-body">
          <ScoreRing value={score} parts={parts} />
          <div className="nb-quality-right">
            <div className="nb-stats">
              <Stat icon={FileText} tone="blue" value={num(summary.requirements.approved)} total={num(summary.requirements.total)} label="requirements approved" title="Requirements approved, out of all requirements found in the document" />
              <Stat icon={FlaskConical} tone="violet" value={num(summary.scenarios.approved)} total={num(summary.scenarios.total)} label="test cases approved" title="Test cases approved, out of all drafts written" />
              <Stat icon={CheckCircle2} tone="green" value={num(ran)} total={num(exec.total)} label="approved tests run" title="Approved test cases with a recorded result" />
              <Stat icon={Bug} tone="red" value={num(defects)} total={num(ran)} label="runs failed or blocked" title="Latest result is Failed or Blocked, out of test cases that have been run" />
            </div>
            <TrendArea days={trend} />
          </div>
        </div>
      </section>

      <section className="nb-card nb-release">
        <div className="nb-card-head"><h3><ShieldCheck size={17} className="nb-head-icon tone-cyan" />Release Readiness</h3></div>
        <ReleaseShield />
        <div className={`nb-release-pill tone-${release.tone}`}>
          {release.go ? <CheckCircle2 size={18} /> : release.tone === 'red' ? <AlertTriangle size={18} /> : <ShieldCheck size={18} />}
          <b>{release.label}</b>
        </div>
        <p className="nb-release-meta">{risks} open risk{risks === 1 ? '' : 's'} <span>|</span> {defects} failed or blocked
          {flows && flows.approved > 0 && <> <span>|</span> flows {flows.passed}/{flows.approved} passed</>}</p>
        <p className="nb-release-detail">{release.detail}</p>
        <button type="button" className="nb-link" onClick={() => onNavigate('release')}>Release details<ArrowRight size={14} /></button>
      </section>
    </div>

    <div className="nb-row nb-row-even">
      <section className="nb-card">
        <div className="nb-card-head">
          <h3><Play size={17} className="nb-head-icon tone-cyan" />End-to-End Flows</h3>
          <span className={`nb-chip${flows?.last_run_at ? '' : ' is-idle'}`}><Clock size={13} />{flows?.last_run_at ? `Last run ${timeAgo(flows.last_run_at)}` : 'Not run yet'}</span>
        </div>
        <div className="nb-stats">
          <Stat icon={CheckCircle2} tone="green" value={num(flows?.passed ?? 0)} total={num(flows?.approved ?? 0)} label="flows passed" title="Approved flows that passed in their latest run" />
          <Stat icon={Bug} tone="red" value={num(flows?.failed ?? 0)} label="failed or blocked" title="Approved flows that failed or were blocked in their latest run" />
          <Stat icon={Target} tone="amber" value={num(flows?.not_verified ?? 0)} label="not verified" title="Approved flows with checks that could not be verified" />
          <Stat icon={Clock} tone="blue" value={num(flows?.not_run ?? 0)} label="not run" title="Approved flows with no run yet" />
        </div>
        {flows?.attention && flows.attention.length > 0 && <ul className="nb-insights" style={{ marginTop: 12 }}>
          {flows.attention.slice(0, 3).map(item => <li key={item.plan_id}><button type="button" onClick={() => onNavigate('flows')}>
            <span className={`nb-dot-icon tone-${item.result === 'NOT_VERIFIED' ? 'amber' : 'red'}`}><AlertTriangle size={13} /></span>
            <span>{item.title}</span>
            <ArrowRight size={14} className="nb-insight-go" />
          </button></li>)}
        </ul>}
        <div style={{ marginTop: 12 }}>
          <button type="button" className="nb-link" onClick={() => onNavigate('flows')}>Open End-to-End Flows<ArrowRight size={14} /></button>
        </div>
      </section>

      <section className="nb-card">
        <div className="nb-card-head">
          <h3><FileSearch size={17} className="nb-head-icon tone-violet" />Exploratory Testing & Findings</h3>
          <span className={`nb-chip${explored?.explored_at ? '' : ' is-idle'}`}><Clock size={13} />{explored?.explored_at ? `Explored ${timeAgo(explored.explored_at)}` : 'Not explored yet'}</span>
        </div>
        <div className="nb-stats">
          <Stat icon={FileSearch} tone="blue" value={num(explored?.screens.length ?? 0)} label="screens mapped" title="Screens discovered by the Explorer" />
          <Stat icon={AlertTriangle} tone="amber" value={num(findingsSummary?.explore_to_confirm ?? 0)} label="explore to confirm" title="Exploratory findings waiting for your confirmation on Explore" />
          <Stat icon={ClipboardList} tone="violet" value={num(findingsSummary?.counts.open ?? 0)} label="findings to decide" title="Open findings across Flows, Usability, Explore, Test runs and UAT results" />
          <Stat icon={Bug} tone="red" value={num(findingsSummary?.counts.defect ?? 0)} label="confirmed defects" title="Findings you decided as Defects" />
        </div>
        {findingsSummary && <p className="nb-release-meta" style={{ marginTop: 10 }}>
          {num(findingsSummary.counts.improvement)} improvement{findingsSummary.counts.improvement === 1 ? '' : 's'} <span>|</span> {num(findingsSummary.counts.question)} question{findingsSummary.counts.question === 1 ? '' : 's'} <span>|</span> {num(findingsSummary.counts.not_issue)} not an issue
        </p>}
        <div style={{ display: 'flex', gap: 16, marginTop: 12 }}>
          <button type="button" className="nb-link" onClick={() => onNavigate('explore')}>Open Explore<ArrowRight size={14} /></button>
          <button type="button" className="nb-link" onClick={() => onNavigate('findings')}>Open Findings<ArrowRight size={14} /></button>
        </div>
      </section>
    </div>

    <div className="nb-row nb-row-even">
      <section className="nb-card nb-card-art-host">
        <ClipboardList size={84} strokeWidth={1.2} className="nb-card-art nb-activity-art" aria-hidden="true" />
        <div className="nb-card-head"><h3><Zap size={17} className="nb-head-icon tone-violet" />Recent Activity</h3><button type="button" className="nb-link" onClick={() => onNavigate('evidence')}>All history<ArrowRight size={14} /></button></div>
        {activity.length ? <ul className="nb-activity">{activity.map(item => {
          const look = activityIcons[activityKind(item.action)]
          const Icon = look.icon
          return <li key={item.id}>
            <span className={`nb-dot-icon tone-${look.tone}`}><Icon size={13} /></span>
            <span className="nb-activity-text">{item.label}{item.times > 1 ? ` (${item.times}${item.more ? '+' : ''} times)` : ''}</span>
            <small>{timeAgo(item.at)}</small>
          </li>
        })}</ul> : <p className="nb-empty">Uploads, decisions and runs will appear here.</p>}
      </section>

      <section className="nb-card nb-card-art-host">
        <InsightBars />
        <div className="nb-card-head"><h3><Lightbulb size={17} className="nb-head-icon tone-amber" />Insights</h3></div>
        <ul className="nb-insights">{insights.map(item => {
          const Icon = item.icon
          return <li key={item.text}><button type="button" onClick={() => onNavigate(item.screen)}>
            <span className={`nb-dot-icon tone-${item.tone}`}><Icon size={13} /></span>
            <span>{item.text}</span>
            <ArrowRight size={14} className="nb-insight-go" />
          </button></li>
        })}</ul>
      </section>
    </div>
  </>
}

function UatCard({ rounds, onNavigate }: { rounds: UatRound[]; onNavigate: (screen: Screen) => void }) {
  const [picked, setPicked] = useState('')
  const round = rounds.find(row => row.id === picked) || rounds[0]
  const roles = round.roles || []
  const open = (filter: Omit<UatFilter, 'round'> = {}) => { openUatWith({ round: round.id, ...filter }); onNavigate('uat') }
  const worst = round.modules.filter(row => row.fail > 0).sort((a, b) => b.fail - a.fail).slice(0, 4)
  const stats: Array<{ key: 'pass' | 'fail' | 'improve' | 'info'; icon: LucideIcon; tone: string; label: string; title: string }> = [
    { key: 'pass', icon: CheckCircle2, tone: 'green', label: 'passed', title: 'Checks that worked as expected' },
    { key: 'fail', icon: Bug, tone: 'red', label: 'failed', title: 'Checks that found a bug' },
    { key: 'improve', icon: Lightbulb, tone: 'amber', label: 'can improve', title: 'Checks that work but are confusing or weak' },
    { key: 'info', icon: FileSearch, tone: 'blue', label: 'observations', title: 'Behaviour noted to confirm' },
  ]
  return <section className="nb-card uat-card" aria-label="UAT Results">
    <div className="nb-card-head">
      <h3><ClipboardList size={17} className="nb-head-icon tone-cyan" />UAT Results · {round.title}</h3>
      {round.tested_on && <span className="nb-chip"><Clock size={13} />Tested {round.tested_on}</span>}
    </div>
    {rounds.length > 1 && <div className="uat-rounds" role="tablist" aria-label="UAT rounds">
      {rounds.map(row => <button key={row.id} type="button" role="tab" aria-selected={row.id === round.id} className={cx('flow-chip', row.id === round.id && 'active')} onClick={() => setPicked(row.id)}>{row.title}</button>)}
    </div>}
    <div className="nb-stats uat-stats">
      <button type="button" className="uat-stat" onClick={() => open()}><Stat icon={ClipboardList} tone="violet" value={num(round.total)} label="checks run" title="All checks in this round" /></button>
      {stats.map(stat => <button key={stat.key} type="button" className="uat-stat" onClick={() => open({ result: stat.key })}><Stat icon={stat.icon} tone={stat.tone} value={num(round.results[stat.key])} label={stat.label} title={stat.title} /></button>)}
      {round.coverage.total > 0 && <button type="button" className="uat-stat" onClick={() => open({ coverage: true })}><Stat icon={Target} tone="blue" value={num(round.coverage.done)} total={num(round.coverage.total)} label="workflow steps done" title="Workflow steps fully checked" /></button>}
    </div>
    <p className="uat-line"><b>Bugs by priority:</b> {bugLine(round)}</p>
    {roles.length > 1 && <>
      <p className="uat-role-title">Results by role</p>
      <UatRoles roles={roles} onOpen={(role, result) => open({ role, result })} />
    </>}
    {worst.length > 0 && <div className="uat-worst">
      <b>Most failures:</b>
      {worst.map(row => <button key={row.module} type="button" className="flow-chip" onClick={() => open({ module: row.module, result: 'fail' })}>{row.module} <small>{row.fail}</small></button>)}
    </div>}
    <button type="button" className="nb-link" onClick={() => open()}>Open UAT Results<ArrowRight size={14} /></button>
  </section>
}

function Stat({ icon: Icon, tone, value, total, label, title }: { icon: LucideIcon; tone: string; value: string; total?: string; label: string; title: string }) {
  return <div className={`nb-stat tone-${tone}`} title={title}>
    <span className={`nb-stat-icon tone-${tone}`}><Icon size={16} /></span>
    <span><b>{value}{total !== undefined && <span className="nb-stat-of"> / {total}</span>}</b><small>{label}</small></span>
  </div>
}

function ScoreRing({ value, parts }: { value: number | null; parts: { label: string; value: number | null }[] }) {
  const radius = 54
  const circumference = 2 * Math.PI * radius
  const shown = value ?? 0
  const title = `Quality score is the average of: ${parts.map(part => `${part.label} ${part.value === null ? '(not measured yet)' : `${part.value}%`}`).join('; ')}`
  return <div className="nb-ring" title={title}>
    <svg viewBox="0 0 140 140" role="img" aria-label={`Quality score ${value === null ? 'not measured yet' : `${value}%`}`}>
      <defs>
        <linearGradient id="nb-ring-grad" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor="#a78bfa" /><stop offset="100%" stopColor="#6366f1" /></linearGradient>
      </defs>
      <circle cx="70" cy="70" r={radius} className="nb-ring-track" />
      <circle cx="70" cy="70" r={radius} className="nb-ring-value" stroke="url(#nb-ring-grad)" strokeDasharray={circumference} strokeDashoffset={circumference * (1 - shown / 100)} transform="rotate(-90 70 70)" />
    </svg>
    <div className="nb-ring-center"><b>{value === null ? '—' : `${value}%`}</b><small>Quality Score</small></div>
  </div>
}

function ReleaseShield() {
  return <svg className="nb-release-art" viewBox="0 0 120 120" aria-hidden="true">
    <defs>
      <linearGradient id="nb-shield" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor="#22d3ee" /><stop offset="100%" stopColor="#6366f1" /></linearGradient>
      <linearGradient id="nb-shield-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="rgba(34,211,238,.3)" /><stop offset="100%" stopColor="rgba(99,102,241,.08)" /></linearGradient>
    </defs>
    <ellipse cx="60" cy="108" rx="40" ry="7" fill="none" stroke="url(#nb-shield)" strokeOpacity=".5" />
    <path d="M60 10 L96 24 V54 C96 78 80 94 60 102 C40 94 24 78 24 54 V24 Z" fill="url(#nb-shield-fill)" stroke="url(#nb-shield)" strokeWidth="2.5" />
    <path d="M60 22 L86 32 V54 C86 72 75 84 60 90 C45 84 34 72 34 54 V32 Z" fill="none" stroke="url(#nb-shield)" strokeOpacity=".4" />
    <path d="M45 56 L56 67 L77 45" fill="none" stroke="#a5f3fc" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
}

function InsightBars() {
  const bars = [20, 32, 44, 58, 72]
  return <svg className="nb-card-art nb-insight-art" viewBox="0 0 120 90" aria-hidden="true">
    <defs>
      <linearGradient id="nb-bars" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#22d3ee" /><stop offset="100%" stopColor="rgba(59,130,246,.15)" /></linearGradient>
    </defs>
    {bars.map((h, i) => <rect key={i} x={8 + i * 22} y={88 - h} width="14" height={h} rx="3" fill="url(#nb-bars)" />)}
    <path d="M6 58 L36 44 L60 48 L104 10" fill="none" stroke="#67e8f9" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M92 9 L106 9 L106 23" fill="none" stroke="#67e8f9" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
}

function TrendArea({ days }: { days: TrendDay[] }) {
  const width = 420
  const height = 96
  const totals = days.map(day => day.passed + day.failed + day.blocked + day.skipped + (day.not_verified || 0))
  const max = Math.max(1, ...totals)
  const step = days.length > 1 ? width / (days.length - 1) : width
  const points = totals.map((value, index) => `${(index * step).toFixed(1)},${(height - 6 - (value / max) * (height - 16)).toFixed(1)}`)
  const line = points.length ? `M${points.join(' L')}` : `M0,${height - 6} L${width},${height - 6}`
  const area = points.length ? `${line} L${width},${height} L0,${height} Z` : ''
  return <div className="nb-trend" title={`Runs per day, last ${days.length || 30} days`}>
    <div className="nb-trend-axis"><span>{max}</span>{max >= 4 && <span>{Math.round(max / 2)}</span>}<span>0</span></div>
    <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id="nb-area" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="rgba(34,211,238,.35)" /><stop offset="100%" stopColor="rgba(34,211,238,0)" /></linearGradient>
        <linearGradient id="nb-line" x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stopColor="#3b82f6" /><stop offset="100%" stopColor="#22d3ee" /></linearGradient>
      </defs>
      {area && <path d={area} fill="url(#nb-area)" />}
      <path d={line} fill="none" stroke="url(#nb-line)" strokeWidth="2.5" vectorEffect="non-scaling-stroke" className="nb-trend-line" />
    </svg>
    {!totals.some(Boolean) && <small className="nb-trend-empty">No test runs recorded in the last 30 days</small>}
  </div>
}
