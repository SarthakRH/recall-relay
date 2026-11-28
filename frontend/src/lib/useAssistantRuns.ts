import { useEffect, useRef, useState } from 'react'
import { newIdempotencyKey } from '../api/client'
import { runActive, type AssistantRun, type AssistantRunsApi, type RunSummary, type StartRun } from '../api/assistantRuns'
import { accessLost, uncertainMutation } from './assistantRuns'

type Attempt = { kind: 'start'; key: string; body: StartRun } | { kind: 'cancel'; key: string; runId: string }
const POLL_MS = 1500
const MAX_POLLS = 120

/** Mounted inside a keyed case/workspace/context boundary. No mutation is automatically retried. */
export function useAssistantRuns(caseId: string, caseVersion: number, api: AssistantRunsApi) {
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [run, setRun] = useState<AssistantRun | null>(null)
  const [loading, setLoading] = useState(true)
  const [opening, setOpening] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [uncertain, setUncertain] = useState<Attempt | null>(null)
  const [paused, setPaused] = useState(false)
  const [denied, setDenied] = useState(false)
  const [historyTick, setHistoryTick] = useState(0)
  const [pollTick, setPollTick] = useState(0)
  const scope = useRef({ alive: false, selection: 0, list: 0, busy: false, controllers: new Set<AbortController>() })
  const readController = useRef<AbortController | null>(null)

  useEffect(() => {
    const state = scope.current
    state.alive = true
    return () => {
      state.alive = false
      state.selection++
      state.list++
      state.controllers.forEach((controller) => controller.abort())
      state.controllers.clear()
    }
  }, [])

  useEffect(() => {
    const state = scope.current
    const token = ++state.list
    const controller = new AbortController()
    state.controllers.add(controller)
    const current = () => state.alive && !controller.signal.aborted && state.list === token
    api.list(caseId, controller.signal).then(({ results }) => {
      if (!current()) return
      if (results.some((item) => item.case_id !== caseId)) throw new Error('Wrong case response')
      setRuns(results)
    }).catch((caught: unknown) => {
      if (!current()) return
      setError(caught)
      if (accessLost(caught)) setDenied(true)
    }).finally(() => {
      state.controllers.delete(controller)
      if (current()) setLoading(false)
    })
    return () => { controller.abort(); state.controllers.delete(controller) }
  }, [api, caseId, historyTick])

  const runId = run?.id
  const active = run ? runActive(run) : false
  useEffect(() => {
    if (!runId || !active || denied) return
    const state = scope.current
    const selection = state.selection
    const controller = new AbortController()
    state.controllers.add(controller)
    readController.current = controller
    let polls = 0
    let timer: ReturnType<typeof setTimeout>
    const current = () => state.alive && !controller.signal.aborted && state.selection === selection
    async function poll() {
      if (!current()) return
      try {
        const { run: next } = await api.get(runId!, controller.signal)
        if (!current()) return
        if (next.case_id !== caseId || next.id !== runId) throw new Error('Wrong run response')
        setRun((previous) => previous?.id === next.id && previous.version > next.version ? previous : next)
        setRuns((previous) => previous.map((item) => item.id === next.id ? next : item))
        if (runActive(next)) {
          if (++polls >= MAX_POLLS) setPaused(true)
          else timer = setTimeout(poll, POLL_MS)
        }
      } catch (caught) {
        if (!current()) return
        setError(caught)
        setPaused(true)
        if (accessLost(caught)) setDenied(true)
      }
    }
    timer = setTimeout(poll, POLL_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
      state.controllers.delete(controller)
    }
  }, [active, api, caseId, denied, pollTick, runId])

  async function open(id: string) {
    const state = scope.current
    readController.current?.abort()
    const selection = ++state.selection
    const controller = new AbortController()
    readController.current = controller
    state.controllers.add(controller)
    setRun(null)
    setOpening(true)
    setError(null)
    setPaused(false)
    const current = () => state.alive && !controller.signal.aborted && state.selection === selection
    try {
      const { run: next } = await api.get(id, controller.signal)
      if (!current()) return
      if (next.id !== id || next.case_id !== caseId) throw new Error('Wrong run response')
      setRun(next)
    } catch (caught) {
      if (!current()) return
      setError(caught)
      if (accessLost(caught)) setDenied(true)
    } finally {
      state.controllers.delete(controller)
      if (current()) setOpening(false)
    }
  }

  async function send(attempt: Attempt) {
    const state = scope.current
    if (!state.alive || state.busy || denied) return
    state.busy = true
    const selection = state.selection
    const controller = new AbortController()
    state.controllers.add(controller)
    readController.current?.abort()
    setBusy(true)
    setOpening(false)
    setError(null)
    try {
      const { run: next } = attempt.kind === 'start'
        ? await api.start(caseId, attempt.body, attempt.key, controller.signal)
        : await api.cancel(attempt.runId, attempt.key, controller.signal)
      if (!state.alive || controller.signal.aborted) return
      if (next.case_id !== caseId || (attempt.kind === 'cancel' && next.id !== attempt.runId)) throw new Error('Wrong mutation response')
      state.list++ // An older list response must not erase the accepted run.
      setLoading(false)
      setUncertain(null)
      setRuns((previous) => [next, ...previous.filter((item) => item.id !== next.id)].slice(0, 20))
      if (state.selection === selection) {
        state.selection++
        setOpening(false)
        setRun(next)
        setPaused(false)
        setPollTick((tick) => tick + 1)
      }
    } catch (caught) {
      if (!state.alive || controller.signal.aborted) return
      setError(caught)
      setPaused(true)
      if (uncertainMutation(caught)) setUncertain(attempt)
      else setUncertain(null)
      if (accessLost(caught)) setDenied(true)
    } finally {
      state.controllers.delete(controller)
      if (state.alive && !controller.signal.aborted) { state.busy = false; setBusy(false) }
    }
  }

  return {
    runs, run, loading, opening, busy, error, uncertain, paused, denied,
    open,
    refreshHistory() { if (!denied) { setLoading(true); setError(null); setHistoryTick((tick) => tick + 1) } },
    refreshRun() { if (run && !denied) { setPaused(false); setError(null); setPollTick((tick) => tick + 1); if (!runActive(run)) void open(run.id) } },
    start(question: string, parent?: string) {
      if (uncertain || busy || !question.trim()) return
      void send({ kind: 'start', key: newIdempotencyKey(), body: {
        question: question.trim(), expected_version: caseVersion, ...(parent ? { parent_run_id: parent } : {}),
      } })
    },
    cancel() { if (run?.can_cancel && !uncertain && !busy) void send({ kind: 'cancel', key: newIdempotencyKey(), runId: run.id }) },
    retrySame() { if (uncertain) void send(uncertain) },
    discardUncertain() { setUncertain(null); setError(null) },
  }
}
