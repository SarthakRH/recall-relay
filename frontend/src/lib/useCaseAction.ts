import { useEffect, useRef, useState } from 'react'
import { newIdempotencyKey, request } from '../api/client'
import type { CaseDetail, CaseMutation } from '../api/types'

/** Explicit identical retries reuse the key. Cleanup fences responses from replaced case/form scopes. */
export function useCaseAction(onCase: (detail: CaseDetail) => void) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const last = useRef<{ signature: string; key: string } | null>(null)
  const life = useRef({ alive: false, busy: false, controller: null as AbortController | null })
  useEffect(() => {
    const state = life.current
    state.alive = true
    return () => { state.alive = false; state.controller?.abort() }
  }, [])

  async function submit(path: string, body: unknown): Promise<boolean> {
    const state = life.current
    if (!state.alive || state.busy) return false
    const signature = `${path}\n${JSON.stringify(body)}`
    const key = last.current?.signature === signature ? last.current.key : newIdempotencyKey()
    last.current = { signature, key }
    state.busy = true
    const controller = new AbortController()
    state.controller = controller
    setBusy(true)
    setError(null)
    try {
      const result = await request<CaseMutation>('POST', path, {
        body, headers: { 'Idempotency-Key': key }, noAutoRetry: true, signal: controller.signal,
      })
      if (!state.alive || controller.signal.aborted) return false
      last.current = null
      onCase(result.case)
      return true
    } catch (caught) {
      if (state.alive && !controller.signal.aborted) setError(caught)
      return false
    } finally {
      if (state.alive && !controller.signal.aborted) { state.busy = false; setBusy(false) }
    }
  }
  return { submit, busy, error, clearError: () => setError(null) }
}
