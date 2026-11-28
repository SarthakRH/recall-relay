import type { ReactNode } from 'react'
import { ApiError } from '../api/client'
import { errorGuidance } from '../lib/errorGuidance'

export function LoadingState({ label }: { label: string }) {
  return (
    <p className="state state-loading" role="status">
      <span className="spinner" aria-hidden="true" /> {label}
    </p>
  )
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state state-empty">
      <p className="state-title">{title}</p>
      {children}
    </div>
  )
}

export function ErrorRecoveryPanel({
  error,
  title = 'Something went wrong',
  onRetry,
}: {
  error: unknown
  title?: string
  onRetry?: () => void
}) {
  const apiError = error instanceof ApiError ? error : new ApiError(0, 'CLIENT_ERROR', String(error))
  return (
    <div className="error-panel" role="alert">
      <p className="error-title">{title}</p>
      <p>{apiError.message}</p>
      <p className="muted">{errorGuidance(apiError)}</p>
      <p className="muted small">
        Code {apiError.code}
        {apiError.requestId ? ` · Request ${apiError.requestId}` : ''}
      </p>
      {onRetry ? (
        <button type="button" className="button secondary" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  )
}
