import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, parseError, request, resetCsrf } from './client'

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetCsrf()
})

describe('parseError', () => {
  it('reads the standard error shape', async () => {
    const error = await parseError(
      json(404, { error: { code: 'NOT_FOUND', message: 'Not found.', request_id: 'r-1', retryable: false, details: {} } }),
    )
    expect([error.status, error.code, error.message, error.requestId]).toEqual([404, 'NOT_FOUND', 'Not found.', 'r-1'])
  })

  it('falls back safely for non-JSON server errors', async () => {
    const error = await parseError(new Response('<html>boom</html>', { status: 502, headers: { 'X-Request-ID': 'r-2' } }))
    expect([error.code, error.retryable, error.requestId]).toEqual(['HTTP_502', true, 'r-2'])
    expect(error.message).not.toContain('<html>')
  })
})

describe('request', () => {
  it('sends the CSRF token on mutations and reuses it', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'tok-1' }))
      .mockResolvedValueOnce(json(200, { ok: 1 }))
      .mockResolvedValueOnce(json(200, { ok: 2 }))
    vi.stubGlobal('fetch', fetchMock)

    await request('POST', '/screenings')
    await request('POST', '/screenings')

    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1][1].headers['X-CSRFToken']).toBe('tok-1')
    expect(fetchMock.mock.calls[2][1].headers['X-CSRFToken']).toBe('tok-1')
  })

  it('refreshes the token once after a CSRF rejection', async () => {
    const csrfFailure = { error: { code: 'PERMISSION_DENIED', message: 'CSRF Failed: CSRF token incorrect.' } }
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'old' }))
      .mockResolvedValueOnce(json(403, csrfFailure))
      .mockResolvedValueOnce(json(200, { csrf_token: 'new' }))
      .mockResolvedValueOnce(json(200, { ok: true }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(request('POST', '/cases', { body: {} })).resolves.toEqual({ ok: true })
    expect(fetchMock.mock.calls[3][1].headers['X-CSRFToken']).toBe('new')
  })

  it('does not retry a role denial', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 't' }))
      .mockResolvedValueOnce(json(403, { error: { code: 'ROLE_REQUIRED', message: 'Operator role needed.' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(request('POST', '/screenings')).rejects.toMatchObject({ code: 'ROLE_REQUIRED' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('reports a network failure as retryable, not as success', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))

    const error = await request('GET', '/cases').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).isNetwork).toBe(true)
    expect((error as ApiError).retryable).toBe(true)
  })
})
