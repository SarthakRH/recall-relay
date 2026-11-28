import { useState, type FormEvent } from 'react'
import { ApiError, request, resetCsrf } from '../api/client'
import type { Me } from '../api/types'
import { ErrorRecoveryPanel } from './Feedback'

export function ReauthModal({
  me,
  mode,
  onSuccess,
  onCancel,
}: {
  me: Me['user']
  mode: 'mfa_only' | 'password_and_mfa'
  onSuccess: () => void
  onCancel: () => void
}) {
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (mode === 'password_and_mfa') {
        if (!password) {
          setError(new ApiError(400, 'VALIDATION_ERROR', 'Password is required for reauthentication.'))
          setBusy(false)
          return
        }
        // Satisfy 5-minute password login rule (updates login_time)
        await request('POST', '/auth/login', {
          body: { email: me.email, password },
          noAutoRetry: true,
        })
        resetCsrf() // Password login rotates Django's CSRF token before the MFA POST.
      }

      if (!code.trim()) {
        setError(new ApiError(400, 'VALIDATION_ERROR', 'Two-factor authentication code is required.'))
        setBusy(false)
        return
      }

      // Satisfy 5-minute MFA verification rule (updates mfa_time)
      await request('POST', '/auth/mfa/verify', {
        body: { code: code.trim() },
        noAutoRetry: true,
      })

      // Clean up sensitive state immediately
      setPassword('')
      setCode('')
      onSuccess()
    } catch (caught) {
      setError(caught)
      setPassword('')
      setCode('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="reauth-title">
      <div className="card modal-content" style={{ maxWidth: '28rem', margin: '2rem auto' }}>
        <h2 id="reauth-title">
          {mode === 'password_and_mfa' ? 'Confirm Identity & Reauthenticate' : 'Two-Factor Authentication Required'}
        </h2>
        <p className="muted small">
          {mode === 'password_and_mfa'
            ? 'This privileged action requires recent password and two-factor verification (within 5 minutes).'
            : 'Enter your 6-digit TOTP code or 16-character recovery code to verify your session.'}
        </p>

        <form onSubmit={submit} noValidate className="form">
          {mode === 'password_and_mfa' ? (
            <div className="field">
              <label htmlFor="reauth-password">Current Password</label>
              <input
                id="reauth-password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
          ) : null}

          <div className="field">
            <label htmlFor="reauth-code">Verification Code</label>
            <input
              id="reauth-code"
              type="text"
              autoComplete="one-time-code"
              placeholder="123456 or recovery code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </div>

          {error ? <ErrorRecoveryPanel error={error} title="Verification failed" /> : null}

          <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'flex-end', marginTop: '1rem' }}>
            <button
              type="button"
              className="button secondary"
              onClick={() => {
                setPassword('')
                setCode('')
                onCancel()
              }}
              disabled={busy}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="button primary"
              disabled={busy || !code.trim() || (mode === 'password_and_mfa' && !password)}
            >
              {busy ? 'Verifying…' : 'Verify & Continue'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
