import { useState, type FormEvent } from 'react'
import { ApiError, request } from '../api/client'
import type { PasswordResetResponse } from '../api/types'
import { ErrorRecoveryPanel } from '../components/Feedback'
import { usePageHeading } from '../lib/focus'
import { navigate } from '../lib/router'

export function PasswordResetConfirmPage() {
  const heading = usePageHeading()
  const searchParams = new URLSearchParams(window.location.search)
  const fragmentParams = new URLSearchParams(window.location.hash.slice(1))
  const token = (fragmentParams.get('token') ?? searchParams.get('token'))?.trim() || ''

  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [clientError, setClientError] = useState<string | null>(null)
  const [serverError, setServerError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [success, setSuccess] = useState(false)

  let isExpired = false
  let isAlreadyUsed = false
  let isInvalidToken = false

  if (serverError instanceof ApiError) {
    const msg = serverError.message.toLowerCase()
    if (msg.includes('expired')) {
      isExpired = true
    } else if (msg.includes('already used') || msg.includes('already been used')) {
      isAlreadyUsed = true
    } else if (msg.includes('invalid or expired')) {
      isInvalidToken = true
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!token) return

    if (!password) {
      setClientError('Password is required.')
      return
    }
    if (password.length < 8) {
      setClientError('Password must be at least 8 characters long.')
      return
    }
    if (password !== confirmPassword) {
      setClientError('Passwords do not match.')
      return
    }

    setBusy(true)
    setClientError(null)
    setServerError(null)
    try {
      await request<PasswordResetResponse>('POST', '/auth/password-reset/confirm', {
        body: { token, password },
      })
      setSuccess(true)
    } catch (caught) {
      setServerError(caught)
      setPassword('')
      setConfirmPassword('')
    } finally {
      setBusy(false)
    }
  }

  if (!token) {
    return (
      <main id="main" className="narrow" tabIndex={-1}>
        <h1 ref={heading} tabIndex={-1}>
          Reset your password
        </h1>
        <div className="card">
          <p className="state-title">Missing reset token</p>
          <p className="muted">The password reset link is invalid or incomplete. Please check your email and use the full link provided.</p>
          <div style={{ marginTop: '1rem' }}>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/forgot-password')}
            >
              Request a new reset link
            </button>
          </div>
        </div>
      </main>
    )
  }

  if (success) {
    return (
      <main id="main" className="narrow" tabIndex={-1}>
        <h1 ref={heading} tabIndex={-1}>
          Password reset complete
        </h1>
        <div className="card">
          <p className="state-title">Your password has been updated</p>
          <p>
            Your new password is now active. All previous sessions have been signed out.
            Please sign in with your new password.
          </p>
          <div style={{ marginTop: '1.5rem' }}>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/')}
            >
              Sign in
            </button>
          </div>
        </div>
      </main>
    )
  }

  return (
    <main id="main" className="narrow" tabIndex={-1}>
      <h1 ref={heading} tabIndex={-1}>
        Set new password
      </h1>

      <div className="card form">
        {isExpired ? (
          <div className="error-panel" role="alert">
            <p className="error-title">Reset Link Expired</p>
            <p>This password reset link has expired. Password reset links are valid for 1 hour.</p>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/forgot-password')}
              style={{ marginTop: '0.5rem' }}
            >
              Request a new reset link
            </button>
          </div>
        ) : isAlreadyUsed ? (
          <div className="error-panel" role="alert">
            <p className="error-title">Token Already Used</p>
            <p>This password reset token has already been used. Each link can only be used once.</p>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/forgot-password')}
              style={{ marginTop: '0.5rem' }}
            >
              Request a new reset link
            </button>
          </div>
        ) : isInvalidToken ? (
          <div className="error-panel" role="alert">
            <p className="error-title">Invalid Reset Link</p>
            <p>This password reset link is invalid or expired.</p>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/forgot-password')}
              style={{ marginTop: '0.5rem' }}
            >
              Request a new reset link
            </button>
          </div>
        ) : (
          <form onSubmit={submit} noValidate className="form">
            <p className="muted">Enter your new password below.</p>

            <div className="field">
              <label htmlFor="new-password">New Password</label>
              <input
                id="new-password"
                type="password"
                autoComplete="new-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="confirm-new-password">Confirm New Password</label>
              <input
                id="confirm-new-password"
                type="password"
                autoComplete="new-password"
                required
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </div>

            {clientError ? <p className="required small" role="alert">{clientError}</p> : null}
            {serverError ? <ErrorRecoveryPanel error={serverError} title="Could not reset password" /> : null}

            <button
              type="submit"
              className="button primary"
              disabled={busy || !password || !confirmPassword}
            >
              {busy ? 'Updating password…' : 'Update Password'}
            </button>

            <p className="muted small" style={{ marginTop: '0.5rem' }}>
              <a
                href="/"
                onClick={(e) => {
                  e.preventDefault()
                  navigate('/')
                }}
              >
                Back to sign in
              </a>
            </p>
          </form>
        )}
      </div>
    </main>
  )
}
