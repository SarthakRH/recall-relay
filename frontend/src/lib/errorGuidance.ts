import type { ApiError } from '../api/client'

// 409 codes that mean "your view is out of date", as opposed to "a required step is missing".
const STALE_CODES = new Set([
  'CASE_VERSION_CONFLICT',
  'CASE_RESOLVED',
  'PHOTO_ALREADY_ATTACHED',
  'STALE_PROPOSAL',
  'PROPOSAL_NOT_PENDING',
  'DIGEST_MISMATCH',
  'STALE_CANDIDATE',
  'IDEMPOTENCY_CONFLICT',
])

export function errorGuidance(error: ApiError): string {
  if (error.isNetwork) return 'Your change was not confirmed. Check the connection, then retry; a retry will not repeat it.'
  if (error.status === 401) return 'Your session ended. Sign in again.'
  if (error.status === 403) return 'Your role or workspace does not allow this.'
  if (error.status === 404) return 'It does not exist, or it belongs to a workspace you cannot access.'
  if (error.status === 409) {
    return STALE_CODES.has(error.code)
      ? 'Something changed since this page loaded. Reload and review before retrying.'
      : 'A required step is missing or already done. Follow the message above, then try again.'
  }
  if (error.retryable || error.status >= 500) return 'This may be temporary. Retry in a moment.'
  return 'Review the details, correct the input, and try again.'
}
