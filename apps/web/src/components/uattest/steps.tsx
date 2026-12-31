import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'
import { cx } from '../../lib/ui'
import type { RoundDetail, Setup } from './types'

export type Tab = 'plan' | 'map' | 'access' | 'checks' | 'review' | 'coverage' | 'reports' | 'roles' | 'settings'
export type Step = 'prepare' | 'checks' | 'results' | 'publish' | 'setup'
export type Prepared = { plan: { items: number; open: number } | null; map: string | null; access: boolean }

export const STEP_TABS: Record<Step, Array<[Tab, string]>> = {
  prepare: [['plan', 'Test plan'], ['map', 'Site map'], ['access', 'Role access']],
  checks: [['checks', 'Checks']],
  results: [['review', 'Review'], ['coverage', 'Coverage']],
  publish: [['reports', 'Publish']],
  setup: [['roles', 'Roles and files'], ['settings', 'Round settings']],
}
const STEPS: Array<[Step, string]> = [['prepare', 'Prepare'], ['checks', 'Checks'], ['results', 'Results'], ['publish', 'Publish']]

export const stepOf = (tab: Tab) => (Object.keys(STEP_TABS) as Step[]).find(s => STEP_TABS[s].some(([id]) => id === tab))!
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`

export function tabDone(tab: Tab, prepared: Prepared | null) {
  if (!prepared) return false
  return tab === 'plan' ? prepared.plan !== null && prepared.plan.open === 0 : tab === 'map' ? prepared.map === 'finished' : tab === 'access' ? prepared.access : false
}

export type Next = { text: string; button: string; tab?: Tab; state?: string; work?: 'run' | 'build' | 'copy' }

/** The one thing to do next in this round. */
export function nextStep(round: RoundDetail, setup: Setup, prepared: Prepared | null): Next | null {
  if (round.status === 'running') return null
  const { counts, checks } = round
  const drafts = checks.filter(c => c.approval_status === 'draft')
  const ready = drafts.filter(c => !c.approval_problem).length
  const waiting = checks.filter(c => c.approval_status === 'approved' && c.run_status !== 'done').length
  if (!setup.roles.length) return { text: 'Add the roles that sign in to the website.', button: 'Set up roles', tab: 'roles' }
  if (!round.environment_id) return { text: 'Choose the test website for this round.', button: 'Choose website', tab: 'settings' }
  if (counts.needs_review) return { text: `Review ${plural(counts.needs_review, 'result')}.`, button: 'Review', tab: 'review' }
  if (waiting) return { text: `Run the ${plural(waiting, 'approved check')}${counts.done ? ' still waiting' : ''}.`, button: counts.done ? `Resume ${plural(waiting, 'check')}` : `Run ${plural(waiting, 'check')}`, work: 'run' }
  if (ready) return { text: `Look through ${plural(ready, 'draft check')} and approve the ones to run.`, button: 'See drafts', tab: 'checks', state: 'draft' }
  if (counts.done && !round.published_round_id) return { text: 'Every result is reviewed. Publish the round.', button: 'Go to Publish', tab: 'reports' }
  if (counts.done) return { text: 'This round is published. Copy it to retest the next build.', button: 'Copy for retest', work: 'copy' }
  if (drafts.length) return { text: `${plural(drafts.length, 'draft')} cannot be approved until you complete ${drafts.length === 1 ? 'it' : 'them'}.`, button: 'See them', tab: 'checks', state: 'problem' }
  if (!prepared) return null
  if (!prepared.plan) return { text: 'Create the test plan from your document.', button: 'Open Test plan', tab: 'plan' }
  if (prepared.map === 'running') return { text: 'PIOS is mapping the website.', button: 'See progress', tab: 'map' }
  if (prepared.map !== 'finished') return prepared.map ? { text: 'Finish mapping the website.', button: 'Open Site map', tab: 'map' } : { text: 'Map the website for each role.', button: 'Open Site map', tab: 'map' }
  if (prepared.plan.open) return { text: `Accept or reject ${plural(prepared.plan.open, 'item')} in the test plan.`, button: 'Open Test plan', tab: 'plan' }
  if (!prepared.access) return { text: 'Set what each role is allowed to do.', button: 'Open Role access', tab: 'access' }
  return { text: 'Let PIOS create the checks.', button: 'Create checks', work: 'build' }
}

export function StepBar({ tab, round, prepared, onStep }: { tab: Tab; round: RoundDetail; prepared: Prepared | null; onStep: (step: Step) => void }) {
  const { counts } = round
  const drafts = counts.total - counts.approved
  const notes: Record<string, string> = {
    prepare: prepared ? `${STEP_TABS.prepare.filter(([id]) => tabDone(id, prepared)).length} of 3 done` : ' ',
    checks: !counts.total ? 'None yet' : drafts ? plural(drafts, 'draft') : `${counts.total} approved`,
    results: counts.needs_review ? `${counts.needs_review} to review` : counts.done ? `${counts.done} reviewed` : 'Not run yet',
    publish: round.published_round_id ? 'Published' : 'Not published',
  }
  const now = stepOf(tab)
  return <nav className="ut-stepbar" aria-label="Steps">{STEPS.map(([id, label], i) =>
    <button key={id} aria-current={now === id ? 'step' : undefined} className={cx(now === id && 'active')} onClick={() => onStep(id)}>
      <i aria-hidden="true">{i + 1}</i><span><b>{label}</b><small>{notes[id]}</small></span></button>)}</nav>
}

export type MenuItem = { label: string; hint?: string; disabled?: boolean; onPick: () => void }

export function Menu({ label, className = 'secondary-btn', disabled, items }: { label: ReactNode; className?: string; disabled?: boolean; items: MenuItem[] }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); button.current?.focus() } }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', key) }
  }, [open])
  if (!items.length) return null
  return <div className="ut-menu" ref={box}>
    <button ref={button} type="button" className={className} disabled={disabled} aria-expanded={open} onClick={() => setOpen(v => !v)}>{label}<ChevronDown size={14} /></button>
    {open && <div className="ut-menu-list">{items.map(item => <button key={item.label} type="button" disabled={item.disabled} onClick={() => { setOpen(false); item.onPick() }}>
      <b>{item.label}</b>{item.hint && <small>{item.hint}</small>}</button>)}</div>}
  </div>
}
