import { ApiError } from '../api/client'

export function runProblem(error: unknown): string {
  if (!(error instanceof ApiError)) return 'The assistant could not be reached. Continue manually or refresh the run history.'
  const code = error.code.toUpperCase()
  if (code === 'AI_DISABLED') return 'AI is turned off. The manual evidence and hold workflows remain available.'
  if (code === 'ASSISTANT_RUN_ACTIVE') return 'A run is already active for this case. Refresh previous runs and open it; do not start another.'
  if (code === 'CASE_VERSION_CONFLICT') return 'The case changed. Reload the case before starting a new run with its current version.'
  if (code === 'IDEMPOTENCY_CONFLICT') return 'This request key belongs to a different request. Check previous runs before starting a new request.'
  if (code === 'CASE_RESOLVED') return 'This case is resolved. Use the existing manual case workflow.'
  if (error.status === 401 || error.status === 403) return 'Your session or permission no longer allows this request. Sign in or check your workspace access. Updates have stopped.'
  if (error.status === 404) return 'The run is unavailable in this workspace. Refresh the case and run history.'
  if (error.status === 429 || code.includes('BUDGET')) return 'The assistant budget or request limit has been reached. Continue with the manual workflow.'
  if (code.startsWith('AI_') || error.status === 503) return 'No approved assistant route is available. Continue manually; an operator must check AI configuration.'
  return error.isNetwork || error.status >= 500
    ? 'The response was not confirmed. Check previous runs. A mutation will not be retried automatically.'
    : 'The assistant request was rejected. Check the case and use the manual workflow.'
}
export const uncertainMutation = (error: unknown) => !(error instanceof ApiError) || error.status === 0 || (error.status >= 500 && !(error.status === 503 && error.code.toUpperCase().startsWith('AI_')))
export const accessLost = (error: unknown) => error instanceof ApiError && [401, 403, 404].includes(error.status)
