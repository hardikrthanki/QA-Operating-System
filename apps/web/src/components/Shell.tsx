import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Bell, Bot, Check, ClipboardCheck, Compass, FileText, Gauge, HelpCircle, History, Inbox, LayoutDashboard, ListChecks, Menu, PlayCircle, PieChart, Route, Settings, X, XCircle } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Health, Project, ProjectSummary, TestingPath } from '../lib/types'
import { cx, testingPath } from '../lib/ui'
import { BrandMark } from './BrandMark'
import { CosmosScene } from './CosmosScene'
import { GlobalSearch } from './GlobalSearch'
import { ScreenGuide } from './ScreenGuide'

export type Screen =
  | 'start' | 'dashboard' | 'setup' | 'review' | 'requirements' | 'scenarios' | 'cases' | 'flows' | 'vision' | 'workflow'
  | 'release' | 'observability' | 'knowledge' | 'explore' | 'findings' | 'uat' | 'uattest' | 'agents' | 'evidence' | 'reports'

export const NEW_PROJECT = '__new__'


type NavItem = { id: Screen; label: string; icon: LucideIcon; also?: Screen[]; planned?: boolean }

const requirementsItem: NavItem = { id: 'requirements', label: 'Requirements', icon: FileText, also: ['review', 'scenarios'] }
const runTestsItem: NavItem = { id: 'cases', label: 'Run Tests', icon: PlayCircle }
const flowsItem: NavItem = { id: 'flows', label: 'End-to-End Flows', icon: Route }
const exploreItem: NavItem = { id: 'explore', label: 'Explore', icon: Compass }
const agentsItem: NavItem = { id: 'agents', label: 'QA Agents', icon: Bot }
const uatTestItem: NavItem = { id: 'uattest', label: 'UAT Testing', icon: ListChecks }

/** Work steps in the order each path uses them; the other path's steps stay one click away. */
function workNav(path: TestingPath): { main: NavItem[]; extra: NavItem[] } {
  return path === 'document'
    ? { main: [requirementsItem, runTestsItem, exploreItem, flowsItem, uatTestItem], extra: [agentsItem] }
    : { main: [exploreItem, flowsItem, uatTestItem], extra: [requirementsItem, runTestsItem, agentsItem] }
}

const resultsNav: NavItem[] = [
  { id: 'uat', label: 'UAT Results', icon: ClipboardCheck },
  { id: 'findings', label: 'Findings', icon: Inbox },
  { id: 'release', label: 'Release', icon: Gauge },
  { id: 'reports', label: 'Reports', icon: PieChart },
  { id: 'evidence', label: 'History', icon: History },
]

const SHOW_ALL_KEY = 'pios.nav.showAllTools'

type Alert = { label: string; screen: Screen; count: number }

export function Shell({
  screen, setScreen, projects, active, summary, suggestions, health, healthChecked, mobileMenu, setMobileMenu, notice, setNotice, children,
}: {
  screen: Screen
  setScreen: (screen: Screen) => void
  projects: Project[]
  active: Project | null
  summary: ProjectSummary | null
  suggestions: number
  health: Health | null
  healthChecked: boolean
  mobileMenu: boolean
  setMobileMenu: (open: boolean) => void
  notice: { text: string; kind: 'success' | 'error' } | null
  setNotice: (notice: { text: string; kind: 'success' | 'error' } | null) => void
  children: ReactNode
}) {
  const go = (next: Screen) => { setScreen(next); setMobileMenu(false) }
  const [bellOpen, setBellOpen] = useState(false)
  const [showAll, setShowAll] = useState(() => localStorage.getItem(SHOW_ALL_KEY) === '1')
  const work = workNav(testingPath(active, summary))
  const shownExtra = work.extra.filter(item => showAll || screen === item.id || Boolean(item.also?.includes(screen)))
  const toggleShowAll = () => setShowAll(value => { localStorage.setItem(SHOW_ALL_KEY, value ? '0' : '1'); return !value })
  const bellRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!bellOpen) return
    const close = (event: MouseEvent) => { if (!bellRef.current?.contains(event.target as Node)) setBellOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [bellOpen])

  const alerts: Alert[] = summary ? [
    { label: 'requirements pending review', screen: 'requirements' as Screen, count: summary.requirements.pending },
    { label: 'draft test cases to review', screen: 'scenarios' as Screen, count: summary.scenarios.pending },
    { label: 'agent suggestions to review', screen: 'agents' as Screen, count: suggestions },
    { label: 'open questions and gaps in the document', screen: 'review' as Screen, count: summary.analysis_status === 'reviewed' ? 0 : summary.open_questions + summary.open_gaps },
    { label: 'failed or blocked tests to retest', screen: 'cases' as Screen, count: summary.execution.failed + summary.execution.blocked },
    { label: 'runs not verified (expected result missing)', screen: 'cases' as Screen, count: summary.execution.not_verified || 0 },
  ].filter(item => item.count > 0) : []

  const renderNav = (items: NavItem[]) => items.map(item => {
    const Icon = item.icon
    const isActive = screen === item.id || Boolean(item.also?.includes(screen))
    return <button key={item.id} className={cx('nav-item', isActive && 'active')} onClick={() => go(item.id)}>
      <Icon size={17} />
      <span className="nav-text">{item.label}</span>
      {item.planned && <span className="nav-planned">Planned</span>}
    </button>
  })

  return <div className="app-shell" data-screen={screen}>
    <CosmosScene />
    <aside className={cx('sidebar', mobileMenu && 'sidebar-open')}>
      <div className="brand">
        <BrandMark size={40} />
        <div className="brand-copy">
          <span>PIOS</span>
          <small>Personal Intelligence Operating System</small>
        </div>
        <button className="icon-btn mobile-close" aria-label="Close navigation" onClick={() => setMobileMenu(false)}><X size={18} /></button>
      </div>
      <nav className="side-nav" aria-label="Main">
        {renderNav([{ id: 'start', label: 'Dashboard', icon: LayoutDashboard }])}
        <div className="nav-section-label">Work</div>
        {renderNav([...work.main, ...shownExtra])}
        {work.extra.length > 0 && <button className="nav-more" onClick={toggleShowAll}>
          {showAll ? 'Show fewer' : '+ More tools'}</button>}
        <div className="nav-section-label">Results</div>
        {renderNav(resultsNav)}
        <div className="nav-divider" />
        {renderNav([{ id: 'setup', label: 'Settings', icon: Settings }])}
      </nav>
    </aside>
    {mobileMenu && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileMenu(false)} />}
    <main className="main-area">
      <header className="topbar">
        <button className="icon-btn menu-trigger" aria-label="Open navigation" onClick={() => setMobileMenu(true)}><Menu size={20} /></button>
        <GlobalSearch active={active} onNavigate={go} />
        <div className="topbar-actions">
          <span className={cx('health-dot', !healthChecked ? 'checking' : health ? 'online' : 'offline')} title={!healthChecked ? 'Checking PIOS' : health ? 'PIOS is running' : 'PIOS is offline'} />
          <div className="bell-wrap" ref={bellRef}>
            <button className="top-icon" aria-label={`Notifications${alerts.length ? ` (${alerts.length})` : ''}`} title="What needs you" onClick={() => setBellOpen(open => !open)}>
              <Bell size={18} />{alerts.length > 0 && <span className="bell-badge">{alerts.length > 9 ? '9+' : alerts.length}</span>}
            </button>
            {bellOpen && <div className="bell-menu" role="menu">
              <b>Waiting for you{active ? ` · ${active.name}` : ''}</b>
              {alerts.length ? alerts.map(item => <button key={item.label} role="menuitem" onClick={() => { setBellOpen(false); go(item.screen) }}>
                <span className="bell-count">{item.count}</span>{item.label}
              </button>) : <small>Nothing is waiting for you.</small>}
            </div>}
          </div>
          <ScreenGuide screen={screen} path={testingPath(active, summary)} onNavigate={go} />
          <button className="top-icon" aria-label="Testing guide" title="Testing guide: step by step" onClick={() => go('workflow')}><HelpCircle size={18} /></button>
        </div>
      </header>
      <section className="page-content">{children}</section>
    </main>
    {notice && <div className={cx('toast', notice.kind)} role="status">{notice.kind === 'success' ? <Check size={17} /> : <XCircle size={17} />}{notice.text}<button className="toast-close" aria-label="Dismiss" onClick={() => setNotice(null)}><X size={15} /></button></div>}
    <span className="sr-only">{projects.length} projects loaded</span>
  </div>
}
