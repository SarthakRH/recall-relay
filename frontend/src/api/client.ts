// Same-origin API client. Centralizes CSRF, JSON handling and the standard error shape.

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null
  readonly details: Record<string, unknown>
  readonly retryable: boolean
  readonly retryAfterSeconds: number | null

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    details: Record<string, unknown> = {},
    retryable = false,
    retryAfterSeconds: number | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
    this.retryable = retryable
    this.retryAfterSeconds = retryAfterSeconds
  }

  get isNetwork(): boolean {
    return this.status === 0
  }
}

type ErrorBody = {
  error?: { code?: unknown; message?: unknown; request_id?: unknown; details?: unknown; retryable?: unknown }
}

export async function parseError(res: Response): Promise<ApiError> {
  let body: ErrorBody | null = null
  try {
    body = (await res.json()) as ErrorBody
  } catch {
    body = null
  }
  const requestId = res.headers.get('X-Request-ID')
  const error = body?.error
  if (error && typeof error.code === 'string') {
    return new ApiError(
      res.status,
      error.code,
      typeof error.message === 'string' ? error.message : 'The request failed.',
      typeof error.request_id === 'string' ? error.request_id : requestId,
      error.details && typeof error.details === 'object' ? (error.details as Record<string, unknown>) : {},
      error.retryable === true,
      /^\d+$/.test(res.headers.get('Retry-After') ?? '') ? Number(res.headers.get('Retry-After')) : null,
    )
  }
  const serverFault = res.status >= 500
  return new ApiError(
    res.status,
    `HTTP_${res.status}`,
    serverFault ? 'The server had a problem. Try again in a moment.' : 'The request failed.',
    requestId,
    {},
    serverFault,
  )
}

let csrfToken: string | null = null

/** Django rotates the CSRF token at login and logout; forget the cached copy then. */
export function resetCsrf(): void {
  csrfToken = null
}

async function ensureCsrf(signal?: AbortSignal): Promise<string> {
  if (!csrfToken) {
    const data = await request<{ csrf_token: string }>('GET', '/auth/csrf', { signal })
    csrfToken = data.csrf_token
  }
  return csrfToken
}

type RequestOptions = {
  signal?: AbortSignal
  body?: unknown
  form?: FormData
  headers?: Record<string, string>
  retriedCsrf?: boolean
  /** Never resend automatically, even after a CSRF rejection (used for potentially charged POSTs). */
  noAutoRetry?: boolean
}

export async function request<T>(
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE',
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', ...options.headers }
  let body: BodyInit | undefined
  if (options.form) {
    body = options.form
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.body)
  }
  if (method !== 'GET') {
    headers['X-CSRFToken'] = await ensureCsrf(options.signal)
  }

  options.signal?.throwIfAborted()
  let res: Response
  try {
    res = await fetch(`/api/v1${path}`, { method, headers, body, credentials: 'same-origin', signal: options.signal })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', 'Cannot reach the server. Check that it is running, then retry.', null, {}, true)
  }

  if (!res.ok) {
    const error = await parseError(res)
    const csrfRejected = res.status === 403 && /csrf/i.test(error.message)
    if (csrfRejected) resetCsrf()
    if (csrfRejected && method !== 'GET' && !options.retriedCsrf && !options.noAutoRetry) {
      resetCsrf()
      return request<T>(method, path, { ...options, retriedCsrf: true })
    }
    throw error
  }
  if (res.status === 204) {
    return undefined as T
  }
  return (await res.json()) as T
}

export function newIdempotencyKey(): string {
  return `web-${crypto.randomUUID()}`
}
