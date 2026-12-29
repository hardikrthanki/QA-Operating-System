import { useCallback, useEffect, useRef, useState } from 'react'
import { request } from './api'

export type RunKind = 'explore' | 'live'
type RunLast = { ended: 'finished' | 'stopped' | 'force_stopped' | 'failed'; detail: string; ended_at: string; stop_requested_at: string | null }
type RunStatus = Record<RunKind, { running: boolean; stop_requested: boolean; started_at: string | null; last: RunLast | null }>

const ENDED: Record<RunLast['ended'], string> = {
  stopped: 'Stopped cleanly',
  force_stopped: 'Force-stopped (it did not finish the current step in time)',
  finished: 'Finished before the stop took effect',
  failed: 'Ended with an error',
}

// Sends Stop, then polls the core until it confirms the run has actually ended and how.
export function useRunStop(projectId: string | undefined, kind: RunKind, stopPath: string) {
  const [phase, setPhase] = useState<'idle' | 'stopping' | 'ended'>('idle')
  const [message, setMessage] = useState('')
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearInterval(timer.current), [])

  const stop = useCallback(async () => {
    if (!projectId) return
    setPhase('stopping')
    setMessage(kind === 'live' ? 'Stop requested. Finishing the current step so no save is cut off half-way…' : 'Stop requested. Finishing the current screen and saving the report…')
    try {
      const response = await request<{ stopping: boolean }>(stopPath, { method: 'POST' })
      if (!response.stopping) { setPhase('ended'); setMessage('Nothing was running, so there was nothing to stop.'); return }
    } catch (error) {
      setPhase('idle')
      setMessage(`Could not send the stop request: ${error instanceof Error ? error.message : 'unknown error'}. Try again.`)
      return
    }
    window.clearInterval(timer.current)
    timer.current = window.setInterval(async () => {
      try {
        const run = (await request<RunStatus>(`/projects/${projectId}/runs`))[kind]
        if (run.running) return
        window.clearInterval(timer.current)
        setPhase('ended')
        setMessage(run.last ? `${ENDED[run.last.ended] || run.last.ended}. ${run.last.detail}`.trim() : 'The run has ended.')
      } catch {
        setMessage('Stop requested, but PIOS could not confirm it yet. Still checking…')
      }
    }, 2000)
  }, [projectId, kind, stopPath])

  const reset = useCallback(() => { window.clearInterval(timer.current); setPhase('idle'); setMessage('') }, [])
  return { phase, message, stop, reset }
}
