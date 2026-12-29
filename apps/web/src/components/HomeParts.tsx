import { useEffect, useState } from 'react'
import { BrainCircuit, Bot, Eye, Rocket } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { request } from '../lib/api'

export type Tone = 'blue' | 'violet' | 'green' | 'amber' | 'red' | 'idle'

type ModuleDef = {
  code: string
  name: string
  verb: string
  detail: string
  icon: LucideIcon
  tone: Tone
  // Agent keys (from the agent registry in orchestrator.py) that make up this module.
  agents: string[]
}

export const modules: ModuleDef[] = [
  { code: 'RIE', name: 'Requirement intelligence', verb: 'Understand', detail: 'Finds conflicting, vague and missing requirements before testing starts.', icon: BrainCircuit, tone: 'blue', agents: ['requirement', 'test-design', 'change-impact', 'clarification', 'test-quality', 'role-matrix'] },
  { code: 'AIR', name: 'Autonomous runner', verb: 'Validate', detail: 'Runs approved test cases automatically in your QA environment.', icon: Bot, tone: 'violet', agents: ['automation', 'defect', 'regression', 'api-test', 'db-check', 'appium'] },
  { code: 'RI', name: 'Release intelligence', verb: 'Decide', detail: 'Turns test results into a release risk score and a go / no-go call.', icon: Rocket, tone: 'green', agents: ['quality', 'review', 'release'] },
  { code: 'OI', name: 'Observability intelligence', verb: 'Observe', detail: 'Watches quality trends after release and flags regressions.', icon: Eye, tone: 'amber', agents: ['triage'] },
]

type RegistryRow = { key: string; name: string; status?: 'ready' | 'planned' }

export function ModuleCards() {
  const [registry, setRegistry] = useState<RegistryRow[] | null>(null)

  useEffect(() => {
    request<RegistryRow[]>('/agents').then(setRegistry).catch(() => setRegistry([]))
  }, [])

  return <section className="home-modules" aria-label="PIOS modules">
    {modules.map(module => {
      const Icon = module.icon
      const mine = (registry ?? []).filter(row => module.agents.includes(row.key))
      const ready = mine.filter(row => row.status === 'ready')
      const planned = mine.filter(row => row.status !== 'ready')
      const badge = registry === null
        ? 'Checking…'
        : ready.length === 0
          ? 'Not started'
          : ready.length === mine.length
            ? `All ${mine.length} agents ready`
            : `${ready.length} of ${mine.length} agents ready`
      return <article key={module.code} className={`home-card module tone-${module.tone}`}>
        <div className="module-top"><span className="module-icon"><Icon size={20} /></span><span className="module-badge">{badge}</span></div>
        <div className="module-code">{module.code}</div>
        <h4>{module.name}</h4>
        <p>{module.detail}</p>
        {registry !== null && <small className="module-agents">
          {ready.length > 0 && <>Ready: {ready.map(row => row.name).join(', ')}. </>}
          {planned.length > 0 && <>Planned: {planned.length}.</>}
        </small>}
        <span className="module-verb">{module.verb}</span>
      </article>
    })}
  </section>
}

export function Ring({ value, tone, caption }: { value: number | null; tone: Tone; caption: string }) {
  const radius = 58
  const circumference = 2 * Math.PI * radius
  const shown = value ?? 0
  return <div className={`home-ring tone-${tone}`}>
    <svg viewBox="0 0 150 150" role="img" aria-label={`${caption}: ${value === null ? 'no data yet' : `${value}%`}`}>
      <circle cx="75" cy="75" r={radius} className="ring-track" />
      <circle cx="75" cy="75" r={radius} className="ring-value" strokeDasharray={circumference} strokeDashoffset={circumference * (1 - shown / 100)} transform="rotate(-90 75 75)" />
    </svg>
    <div className="ring-center"><b>{value === null ? '—' : `${value}%`}</b><small>{caption}</small></div>
  </div>
}

export function Meter({ label, value, tone }: { label: string; value: number | null; tone: Tone }) {
  return <div className={`meter tone-${tone}`}>
    <div className="meter-head"><span>{label}</span><b>{value === null ? '—' : `${value}%`}</b></div>
    <div className="meter-track"><span style={{ width: `${value ?? 0}%` }} /></div>
  </div>
}
