import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Target, X } from 'lucide-react'
import { request } from '../../lib/api'
import { cx } from '../../lib/ui'
import { COVERAGE_LABELS, COVERAGE_TONES } from './types'
import type { UatCoverageCounts, UatCoverageState, UatOverall, UatOverallStep } from './types'

const STATES: UatCoverageState[] = ['done', 'partial', 'not_run']
const COLOURS: Record<UatCoverageState, string> = { done: '#4ade80', partial: '#fbbf24', not_run: '#64748b' }
const MAX_SEGMENTS = 24
const percent = (part: number, whole: number) => whole ? Math.round(part * 100 / whole) : 0
const stepName = (step: UatOverallStep) => `${step.step ? `${step.step}. ` : ''}${step.action}`
const shortName = (module: string) => module.replace(/\s*\([^)]*\)\s*$/, '') || module

export function useUatOverall(projectId: string, version: unknown) {
  const [data, setData] = useState<{ projectId: string; overall: UatOverall | null; failed: boolean } | null>(null)
  useEffect(() => {
    if (!projectId) return
    let live = true
    request<UatOverall>(`/projects/${projectId}/uat-coverage`)
      .then(overall => { if (live) setData({ projectId, overall, failed: false }) })
      .catch(() => { if (live) setData({ projectId, overall: null, failed: true }) })
    return () => { live = false }
  }, [projectId, version])
  return data?.projectId === projectId ? data : null
}

function Donut({ counts }: { counts: UatCoverageCounts }) {
  const radius = 52
  const length = 2 * Math.PI * radius
  let offset = 0
  return <div className="cover-donut">
    <svg viewBox="0 0 140 140" role="img" aria-label={`${counts.done} of ${counts.total} workflow steps done`}>
      <circle cx="70" cy="70" r={radius} className="cover-donut-track" />
      {STATES.filter(state => counts[state] > 0).map(state => {
        const part = length * counts[state] / counts.total
        const circle = <circle key={state} cx="70" cy="70" r={radius} stroke={COLOURS[state]} strokeDasharray={`${Math.max(part - 2, 1)} ${length}`}
          strokeDashoffset={-offset} transform="rotate(-90 70 70)"><title>{`${COVERAGE_LABELS[state]}: ${counts[state]}`}</title></circle>
        offset += part
        return circle
      })}
    </svg>
    <div className="cover-donut-center"><b>{percent(counts.done, counts.total)}%</b><small>covered</small></div>
  </div>
}

function Stack({ counts, scale = counts.total }: { counts: UatCoverageCounts; scale?: number }) {
  return <div className="cover-stack" aria-hidden="true">
    {STATES.filter(state => counts[state] > 0).map(state => <i key={state} style={{ width: `${counts[state] * 100 / scale}%`, background: COLOURS[state] }} />)}
  </div>
}

function roundCounts(overall: UatOverall) {
  return overall.rounds.map(round => {
    const counts: UatCoverageCounts = { total: 0, done: 0, partial: 0, not_run: 0 }
    for (const step of overall.steps) {
      const seen = step.rounds.find(row => row.round_id === round.id)
      if (seen) { counts.total += 1; counts[seen.state] += 1 }
    }
    return { ...counts, id: round.id, title: round.title }
  })
}

function Charts({ overall, selected, onModule }: { overall: UatOverall; selected?: string; onModule: (module: string) => void }) {
  const [onlyOpen, setOnlyOpen] = useState(false)
  const rounds = useMemo(() => roundCounts(overall), [overall])
  const byModule = useMemo(() => {
    const map = new Map<string, UatOverallStep[]>()
    for (const step of overall.steps) map.set(step.module, [...(map.get(step.module) || []), step])
    return map
  }, [overall])
  const full = overall.modules.filter(row => row.done === row.total).length
  const openModules = overall.modules.length - full
  const modules = onlyOpen ? overall.modules.filter(row => row.done < row.total) : overall.modules
  return <div className="cover-charts">
    <div className="cover-side">
      <Donut counts={overall} />
      <p className="cover-caption">{overall.done} of {overall.total} workflow steps done</p>
      <ul className="cover-legend">
        {STATES.map(state => <li key={state}><i style={{ background: COLOURS[state] }} />{COVERAGE_LABELS[state]}<b>{overall[state]}</b></li>)}
      </ul>
      {rounds.length > 1 && <div className="cover-rounds">
        <p className="cover-title">By round</p>
        {rounds.map(round => <div key={round.id} title={`${STATES.map(state => `${COVERAGE_LABELS[state]} ${round[state]}`).join(' · ')}. The full bar is all ${overall.total} steps.`}>
          <span>{round.title}<b>{round.done} / {round.total}</b></span>
          <Stack counts={round} scale={overall.total} />
        </div>)}
      </div>}
    </div>
    <div className="cover-main">
      <div className="cover-main-head">
        <p className="cover-title">Coverage by module <small>{full} of {overall.modules.length} fully covered</small></p>
        {openModules > 0 && <div className="findings-tabs">
          <button type="button" className={cx('flow-chip', !onlyOpen && 'active')} onClick={() => setOnlyOpen(false)}>All</button>
          <button type="button" className={cx('flow-chip', onlyOpen && 'active')} onClick={() => setOnlyOpen(true)}>With open steps <small>{openModules}</small></button>
        </div>}
      </div>
      <div className="cover-grid">
        {modules.map(row => {
          const steps = byModule.get(row.module) || []
          const label = `${row.module}: ${row.done} of ${row.total} steps done`
          return <button key={row.module} type="button" title={label} aria-label={label} aria-pressed={selected === undefined ? undefined : selected === row.module}
            className={cx('cover-module', row.done === row.total ? 'is-full' : 'is-open', selected === row.module && 'active')} onClick={() => onModule(row.module)}>
            <span className="cover-module-name"><span>{shortName(row.module)}</span><b>{row.done}/{row.total}</b></span>
            {steps.length <= MAX_SEGMENTS
              ? <span className="cover-steps">{steps.map((step, index) => <i key={index} style={{ background: COLOURS[step.state] }} title={`${stepName(step)} · ${COVERAGE_LABELS[step.state]}`} />)}</span>
              : <Stack counts={row} />}
          </button>
        })}
      </div>
      <small className="muted cover-foot">
        Each block is one workflow step. Click a module to see its steps.
        {overall.rounds.length > 1 ? ' A step counts as done once any round completed it.' : ` From ${overall.rounds[0]?.title}.`}
        {overall.other_rounds > 0 && ` ${overall.other_rounds} older ${overall.other_rounds === 1 ? 'round' : 'rounds'} based on a different document ${overall.other_rounds === 1 ? 'is' : 'are'} left out.`}
      </small>
    </div>
  </div>
}

export function UatOverallCard({ overall, onOpen }: { overall: UatOverall; onOpen: (module?: string) => void }) {
  const open = overall.total - overall.done
  return <section className="nb-card uat-card" aria-label="Overall workflow coverage">
    <div className="nb-card-head">
      <h3><Target size={17} className="nb-head-icon tone-cyan" />Overall workflow coverage</h3>
      {overall.basis && <span className="nb-chip uat-cover-basis" title={overall.basis}>{overall.basis}</span>}
    </div>
    <Charts overall={overall} onModule={onOpen} />
    <button type="button" className="nb-link" onClick={() => onOpen()}>{open ? `See ${open} open ${open === 1 ? 'step' : 'steps'}` : 'Open overall coverage'}<ArrowRight size={14} /></button>
  </section>
}

export function UatOverallView({ overall, startModule = '', startOpen = false }: { overall: UatOverall; startModule?: string; startOpen?: boolean }) {
  const openCount = overall.total - overall.done
  const [state, setState] = useState<UatCoverageState | 'open' | ''>(startModule || !openCount ? '' : 'open')
  const [module, setModule] = useState(startModule)
  const [listed, setListed] = useState(startOpen || Boolean(startModule))
  const list = useRef<HTMLDivElement>(null)
  const steps = overall.steps.filter(step => (!module || step.module === module)
    && (!state || (state === 'open' ? step.state !== 'done' : step.state === state)))
  const scope = overall.modules.find(row => row.module === module) || overall
  const filters: Array<[typeof state, string, number]> = [['open', 'Still open', scope.total - scope.done], ['', 'All', scope.total],
    ...STATES.map(name => [name, COVERAGE_LABELS[name], scope[name]] as [UatCoverageState, string, number])]
  useEffect(() => { if (startModule) list.current?.scrollIntoView({ block: 'start' }) }, [startModule])
  function pick(next: string) {
    if (next === module) { setModule(''); return }
    setModule(next); setState(''); setListed(true)
    requestAnimationFrame(() => list.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }))
  }
  return <>
    <section className="nb-card uat-summary">
      <div><h3>Overall workflow coverage</h3>{overall.basis && <small className="muted">{overall.basis}</small>}</div>
      <Charts overall={overall} selected={module} onModule={pick} />
      <div><button className="secondary-btn" aria-expanded={listed} onClick={() => setListed(value => !value)}>{listed ? 'Hide step details' : 'Show step details'}</button></div>
    </section>
    {listed && <>
    <div ref={list} className="uat-filters cover-list-head">
      <div className="findings-tabs">
        {filters.map(([id, label, count]) => <button key={id || 'all'} className={cx('flow-chip', state === id && 'active')} onClick={() => setState(id)}>{label} <small>{count}</small></button>)}
      </div>
      {module && <button className="flow-chip active cover-picked" onClick={() => setModule('')} aria-label={`Show all modules instead of ${module}`}>{shortName(module)} <X size={12} /></button>}
    </div>
    <section className="nb-card uat-table-wrap"><table className="uat-table">
      <thead><tr><th>Module</th><th>Step</th><th>Status</th><th>What each round found</th></tr></thead>
      <tbody>{steps.map((step, index) => <tr key={index}>
        <td>{shortName(step.module)}</td><td>{stepName(step)}</td>
        <td><span className={`status-badge ${COVERAGE_TONES[step.state]}`}>{COVERAGE_LABELS[step.state]}</span></td>
        <td><ul className="uat-cover-notes">{step.rounds.map(row => <li key={row.round_id}><b>{row.round}:</b> {COVERAGE_LABELS[row.state]}{row.note ? `. ${row.note}` : ''}</li>)}</ul></td>
      </tr>)}
      {steps.length === 0 && <tr><td colSpan={4}>No workflow steps match these filters.</td></tr>}
      </tbody>
    </table></section>
    </>}
  </>
}
