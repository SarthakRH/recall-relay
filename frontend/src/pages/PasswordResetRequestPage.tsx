import { useState, type FormEvent } from 'react'
import { ApiError, request } from '../api/client'
import type { PasswordResetResponse } from '../api/types'
import { ErrorRecoveryPanel } from '../components/Feedback'
import { usePageHeading } from '../lib/focus'
import { navigate } from '../lib/router'

export function PasswordResetRequestPage() {
  const heading = usePageHeading()
  const [email, setEmail] = useState('')
  const [submitted, setSubmitted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!email.trim()) return

    setBusy(true)
    setError(null)
    try {
      await request<PasswordResetResponse>('POST', '/auth/password-reset', {
        body: { email: email.trim() },
      })
      // Always show generic confirmation
      setSubmitted(true)
    } catch (caught) {
      if (caught instanceof ApiError && (caught.code === 'TOO_MANY_ATTEMPTS' || caught.status === 429)) {
        setError(caught)
      } else {
        // Uniform generic behavior
        setSubmitted(true)
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <main id="main" className="narrow" tabIndex={-1}>
      <h1 ref={heading} tabIndex={-1}>
        Reset your password
      </h1>

      {submitted ? (
        <div className="card">
          <p className="state-title">Check your email</p>
          <p>
            If an active account exists with that email address, a password reset link has been sent.
            Please check your email outbox for instructions.
          </p>
          <div style={{ marginTop: '1.5rem' }}>
            <button
              type="button"
              className="button primary"
              onClick={() => navigate('/')}
            >
              Return to sign in
            </button>
          </div>
        </div>
      ) : (
        <form className="card form" onSubmit={submit} noValidate>
          <p className="muted">
            Enter the email address associated with your account and we will send you a link to reset your password.
          </p>
          <div className="field">
            <label htmlFor="reset-email">Email</label>
            <input
              id="reset-email"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          {error ? <ErrorRecoveryPanel error={error} title="Password reset request failed" /> : null}

          <button type="submit" className="button primary" disabled={busy || !email.trim()}>
            {busy ? 'Sending link…' : 'Send Reset Link'}
          </button>

          <p className="muted small" style={{ marginTop: '0.5rem' }}>
            Remember your password?{' '}
            <a
              href="/"
              onClick={(e) => {
                e.preventDefault()
                navigate('/')
              }}
            >
              Sign in
            </a>
          </p>
        </form>
      )}
    </main>
  )
}
