// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { assistantRunsApi } from './assistantRuns'
import { resetCsrf } from './client'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
beforeEach(() => { vi.useFakeTimers(); resetCsrf() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); resetCsrf() })

describe('T12 frontend API contract', () => {
  it('uses only documented paths, envelopes, version and idempotency headers', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(json(200, { csrf_token: 'synthetic-csrf' }))
      .mockResolvedValueOnce(json(202, { run: { id: 'run-1' } })).mockResolvedValueOnce(json(200, { results: [] }))
      .mockResolvedValueOnce(json(200, { run: { id: 'run-1' } })).mockResolvedValueOnce(json(200, { run: { id: 'run-1', status: 'cancelled' } }))
    vi.stubGlobal('fetch', fetcher)
    const signal = new AbortController().signal
    const body = { question: 'Synthetic question', expected_version: 3, parent_run_id: 'parent-1' }
    expect(await assistantRunsApi.start('case-1', body, 'synthetic-key', signal)).toEqual({ run: { id: 'run-1' } })
    await assistantRunsApi.list('case-1', signal); await assistantRunsApi.get('run-1', signal); await assistantRunsApi.cancel('run-1', 'synthetic-cancel', signal)
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(['/api/v1/auth/csrf', '/api/v1/cases/case-1/assistant/runs', '/api/v1/cases/case-1/assistant/runs', '/api/v1/assistant/runs/run-1', '/api/v1/assistant/runs/run-1/cancel'])
    const start = fetcher.mock.calls[1][1]
    expect(JSON.parse(start.body)).toEqual(body)
    expect(start.headers['Idempotency-Key']).toBe('synthetic-key'); expect(start.headers['X-CSRFToken']).toBe('synthetic-csrf')
    expect(fetcher.mock.calls[4][1].headers['Idempotency-Key']).toBe('synthetic-cancel')
    expect(JSON.parse(fetcher.mock.calls[4][1].body)).toEqual({})
    expect(fetcher.mock.calls[3][1].credentials).toBe('same-origin')
  })

  it('never automatically retries start or cancel after CSRF rejection', async () => {
    const fetcher = vi.fn().mockImplementation(async (url: string) => url.endsWith('/csrf')
      ? json(200, { csrf_token: 'synthetic' }) : json(403, { error: { code: 'PERMISSION_DENIED', message: 'CSRF Failed' } }))
    vi.stubGlobal('fetch', fetcher)
    const signal = new AbortController().signal
    await expect(assistantRunsApi.start('case-1', { question: 'Synthetic', expected_version: 3 }, 'key-1', signal)).rejects.toMatchObject({ status: 403 })
    expect(fetcher).toHaveBeenCalledTimes(2)
    await expect(assistantRunsApi.cancel('run-1', 'key-2', signal)).rejects.toMatchObject({ status: 403 })
    expect(fetcher).toHaveBeenCalledTimes(4)
  })

  it('bounds GET to 15 seconds and performs no automatic retry', async () => {
    const fetcher = vi.fn((_url: string, options: RequestInit) => new Promise<Response>((_resolve, reject) => {
      options.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    }))
    vi.stubGlobal('fetch', fetcher)
    const result = assistantRunsApi.get('run-1', new AbortController().signal).catch((error: unknown) => error)
    await vi.advanceTimersByTimeAsync(15000)
    expect(await result).toMatchObject({ status: 0 })
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true)
  })

  it('aborts a pending GET when its component scope ends', async () => {
    const fetcher = vi.fn((_url: string, options: RequestInit) => new Promise<Response>((_resolve, reject) => {
      options.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    }))
    vi.stubGlobal('fetch', fetcher)
    const controller = new AbortController()
    const operation = assistantRunsApi.list('case-1', controller.signal).catch((error: unknown) => error)
    controller.abort(); await operation
    expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true)
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('does not send a mutation if context changes while CSRF is loading', async () => {
    let resolve!: (response: Response) => void
    const pending = new Promise<Response>((yes) => { resolve = yes })
    const fetcher = vi.fn().mockReturnValue(pending)
    vi.stubGlobal('fetch', fetcher)
    const controller = new AbortController()
    const operation = assistantRunsApi.start('case-1', { question: 'Synthetic', expected_version: 3 }, 'old-key', controller.signal).catch((error: unknown) => error)
    controller.abort(); resolve(json(200, { csrf_token: 'synthetic' })); await operation
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(fetcher.mock.calls[0][0]).toBe('/api/v1/auth/csrf')
  })
})
