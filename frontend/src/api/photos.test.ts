import { afterEach, expect, it, vi } from 'vitest'
import { resetCsrf } from './client'
import { photoApi } from './photos'

afterEach(() => { vi.unstubAllGlobals(); resetCsrf() })

it('sends retry reason and idempotency key once and preserves Retry-After', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: 'token' })))
    .mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: 'THROTTLED', message: 'Limit' } }), { status: 429, headers: { 'Retry-After': '60' } }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(photoApi.retry('case-1', 'photo-1', 'Worker restored', 'web-retry-123')).rejects.toMatchObject({ retryAfterSeconds: 60 })
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/cases/case-1/photos/photo-1/retry')
  expect(fetchMock.mock.calls[1][1].headers['Idempotency-Key']).toBe('web-retry-123')
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ reason: 'Worker restored' })
})

it('uploads multipart with CSRF and does not automatically repeat a rejected mutation', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: 'photo-token' }), { status: 200 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: 'CSRF_FAILED', message: 'CSRF Failed.' } }), { status: 403 }))
  vi.stubGlobal('fetch', fetchMock)
  const file = new File(['jpeg'], 'label.jpg', { type: 'image/jpeg' })

  await expect(photoApi.upload('case-1', file)).rejects.toMatchObject({ status: 403 })
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/cases/case-1/photos')
  const options = fetchMock.mock.calls[1][1]
  expect(options.headers['X-CSRFToken']).toBe('photo-token')
  expect(options.headers['Content-Type']).toBeUndefined()
  expect(options.body).toBeInstanceOf(FormData)
  expect(options.body.get('photo')).toBe(file)
})

it('uses the documented list cursor and single-photo status routes', async () => {
  const page = { results: [], next_cursor: 'next/opaque+cursor', has_more: true }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify(page), { status: 200 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ photo_id: 'photo-1', state: 'ready' }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(photoApi.list('case/one', 'prior/opaque+cursor')).resolves.toEqual(page)
  await photoApi.status('case/one', 'photo/one')
  expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/cases/case%2Fone/photos?limit=20&cursor=prior%2Fopaque%2Bcursor')
  expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/cases/case%2Fone/photos/photo%2Fone')
  expect(fetchMock.mock.calls[0][1].method).toBe('GET')
  expect(fetchMock.mock.calls[1][1].method).toBe('GET')
})

it('sends attachment JSON, CSRF and caller-supplied idempotency key without automatic retry', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: 'photo-token' }), { status: 200 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: 'CSRF_FAILED', message: 'CSRF Failed.' } }), { status: 403 }))
  vi.stubGlobal('fetch', fetchMock)
  const body = { expected_version: 3, caption: 'Label on unit 4', origin: 'stock_check' as const, origin_note: '', captured_at: null }

  await expect(photoApi.attach('case-1', 'photo-1', body, 'web-test-key-123')).rejects.toMatchObject({ status: 403 })
  expect(fetchMock).toHaveBeenCalledTimes(2)
  const [url, options] = fetchMock.mock.calls[1]
  expect(url).toBe('/api/v1/cases/case-1/photos/photo-1/evidence')
  expect(options.headers['X-CSRFToken']).toBe('photo-token')
  expect(options.headers['Idempotency-Key']).toBe('web-test-key-123')
  expect(JSON.parse(options.body)).toEqual(body)
})

it('fetches verified sanitized content with the session and without caching', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(['pixels'], { type: 'image/png' }), {
    status: 200, headers: { 'Content-Type': 'image/png' },
  }))
  vi.stubGlobal('fetch', fetchMock)
  const blob = await photoApi.content('case-1', 'photo-1')
  expect(blob.type).toBe('image/png')
  expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/cases/case-1/photos/photo-1/content')
  expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'GET', credentials: 'same-origin', cache: 'no-store' })
  expect(fetchMock.mock.calls[0][1].headers.Accept).toContain('application/json')
})
