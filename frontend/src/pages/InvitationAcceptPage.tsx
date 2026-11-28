import { useState, type FormEvent } from 'react'
import { ApiError, request } from '../api/client'
import type { InvitationAcceptResult, Me } from '../api/types'
import { ErrorRecoveryPanel } from '../components/Feedback'
import { usePageHeading } from '../lib/focus'
import { navigate } from '../lib/router'

export function InvitationAcceptPage({
  me,
  onSessionRefresh,
  onSignOut,
}: {
  me: Me['user'] | null
  onSessionRefresh: () => void
  onSignOut: () => void
}) {
  const heading = usePageHeading()
  const searchParams = new URLSearchParams(window.location.search)
  const fragmentParams = new URLSearchParams(window.location.hash.slice(1))
  const token = (fragmentParams.get('token') ?? searchParams.get('token'))?.trim() || ''

  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [mfaCode, setMfaCode] = useState('')
  const [needsMfa, setNeedsMfa] = useState(false)
  const [clientError, setClientError] = useState<string | null>(null)
  const [serverError, setServerError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [success, setSuccess] = useState<InvitationAcceptResult | null>(null)

  // Feedback categorisation
  let specificMessage: string | null = null
  let isExpired = false
  let isAlreadyUsed = false
  let isMismatched = false
  let isExistingAccountAnon = false

  if (serverError instanceof ApiError) {
    const msg = serverError.message.toLowerCase()
    if (serverError.code === 'MFA_REQUIRED') {
      // MFA step-up required
    } else if (serverError.code === 'MISMATCHED_USER') {
      isMismatched = true
      specificMessage = 'This invitation is for a different account. Please sign out and sign in as the invited user.'
    } else if (serverError.code === 'NOT_AUTHENTICATED' || serverError.status === 401) {
      isExistingAccountAnon = true
      specificMessage = 'This invitation belongs to an existing Recall Relay account. Please sign in to accept it.'
    } else if (msg.includes('expired')) {
      isExpired = true
      specificMessage = 'This invitation has expired. Please ask the workspace owner to send a new invitation.'
    } else if (msg.includes('already been accepted') || msg.includes('already used')) {
      isAlreadyUsed = true
      specificMessage = 'This invitation has already been accepted.'
    }
  }

  async function handleAcceptExisting(event: FormEvent) {
    event.preventDefault()
    if (!token) return
    setBusy(true)
    setServerError(null)
    setClientError(null)
    try {
      const res = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
        body: { token },
      })
      setSuccess(res)
      onSessionRefresh()
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'MFA_REQUIRED') {
        setNeedsMfa(true)
      } else {
        setServerError(caught)
      }
    } finally {
      setBusy(false)
    }
  }

  async function handleMfaVerifyAndAccept(event: FormEvent) {
    event.preventDefault()
    if (!mfaCode.trim()) {
      setClientError('Verification code is required.')
      return
    }
    setBusy(true)
    setServerError(null)
    setClientError(null)
    try {
      await request('POST', '/auth/mfa/verify', { body: { code: mfaCode.trim() } })
      const res = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
        body: { token },
      })
      setSuccess(res)
      onSessionRefresh()
    } catch (caught) {
      setServerError(caught)
    } finally {
      setBusy(false)
    }
  }

  async function handleAcceptNew(event: FormEvent) {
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
    setServerError(null)
    setClientError(null)
    try {
      const res = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
        body: { token, password },
      })
      setSuccess(res)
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
          Workspace Invitation
        </h1>
        <div className="card">
          <p className="state-title">Missing invitation token</p>
          <p className="muted">The invitation link is incomplete. Please check your email and use the full link provided.</p>
          <p>
            <a href="/" onClick={(e) => { e.preventDefault(); navigate('/'); }}>
              Return to sign in
            </a>
          </p>
        </div>
      </main>
    )
  }

  if (success) {
    return (
      <main id="main" className="narrow" tabIndex={-1}>
        <h1 ref={heading} tabIndex={-1}>
          Invitation Accepted
        </h1>
        <div className="card">
          <p className="state-title">Welcome to the workspace!</p>
          <p>{success.message || 'You have successfully joined the workspace.'}</p>
          <p className="muted small">Account: {success.email}</p>
          <div style={{ marginTop: '1rem' }}>
            <button
              type="button"
              className="button primary"
              onClick={() => {
                onSessionRefresh()
                navigate('/')
              }}
            >
              Continue
            </button>
          </div>
        </div>
      </main>
    )
  }

  return (
    <main id="main" className="narrow" tabIndex={-1}>
      <h1 ref={heading} tabIndex={-1}>
        Join Workspace
      </h1>

      {me ? (
        <div className="card form">
          <p>
            You are signed in as <strong>{me.email}</strong>.
          </p>

          {needsMfa ? (
            <form onSubmit={handleMfaVerifyAndAccept} noValidate className="form">
              <div className="field">
                <label htmlFor="mfa-code">Two-Factor Authentication Code</label>
                <p className="muted small">
                  Enter the 6-digit code from your authenticator app (or a 16-character recovery code) to accept this invitation.
                </p>
                <input
                  id="mfa-code"
                  type="text"
                  autoComplete="one-time-code"
                  required
                  value={mfaCode}
                  onChange={(e) => setMfaCode(e.target.value)}
                />
              </div>

              {clientError ? <p className="required small" role="alert">{clientError}</p> : null}
              {serverError ? <ErrorRecoveryPanel error={serverError} title="Verification failed" /> : null}

              <button type="submit" className="button primary" disabled={busy || !mfaCode.trim()}>
                {busy ? 'Verifying…' : 'Verify & Accept Invitation'}
              </button>
            </form>
          ) : isMismatched ? (
            <div className="error-panel" role="alert">
              <p className="error-title">Account mismatch</p>
              <p>{specificMessage}</p>
              <button type="button" className="button secondary" onClick={onSignOut} style={{ marginTop: '0.5rem' }}>
                Sign out
              </button>
            </div>
          ) : (
            <form onSubmit={handleAcceptExisting} noValidate className="form">
              {specificMessage ? (
                <div className="error-panel" role="alert">
                  <p className="error-title">{isExpired ? 'Invitation Expired' : isAlreadyUsed ? 'Invitation Already Accepted' : 'Cannot Accept Invitation'}</p>
                  <p>{specificMessage}</p>
                  {isAlreadyUsed ? (
                    <button type="button" className="button secondary" onClick={() => navigate('/')} style={{ marginTop: '0.5rem' }}>
                      Go to Workspaces
                    </button>
                  ) : null}
                </div>
              ) : serverError ? (
                <ErrorRecoveryPanel error={serverError} title="Could not accept invitation" />
              ) : null}

              {!isExpired && !isAlreadyUsed ? (
                <button type="submit" className="button primary" disabled={busy}>
                  {busy ? 'Accepting…' : 'Accept Invitation & Join'}
                </button>
              ) : null}

              <div style={{ marginTop: '0.5rem' }}>
                <button type="button" className="button link" onClick={onSignOut}>
                  Sign in with a different account
                </button>
              </div>
            </form>
          )}
        </div>
      ) : (
        <div className="card form">
          {isExistingAccountAnon ? (
            <div className="error-panel" role="alert">
              <p className="error-title">Existing Account Required</p>
              <p>{specificMessage}</p>
              <button
                type="button"
                className="button primary"
                onClick={() => navigate('/')}
                style={{ marginTop: '0.5rem' }}
              >
                Sign in to accept
              </button>
            </div>
          ) : isExpired ? (
            <div className="error-panel" role="alert">
              <p className="error-title">Invitation Expired</p>
              <p>{specificMessage}</p>
              <p>
                <a href="/" onClick={(e) => { e.preventDefault(); navigate('/'); }}>
                  Return to sign in
                </a>
              </p>
            </div>
          ) : isAlreadyUsed ? (
            <div className="error-panel" role="alert">
              <p className="error-title">Invitation Already Accepted</p>
              <p>{specificMessage}</p>
              <button
                type="button"
                className="button primary"
                onClick={() => navigate('/')}
                style={{ marginTop: '0.5rem' }}
              >
                Sign in to your account
              </button>
            </div>
          ) : (
            <form onSubmit={handleAcceptNew} noValidate className="form">
              <p className="muted">
                Create a new password to set up your account and accept your invitation.
              </p>

              <div className="field">
                <label htmlFor="password">Password</label>
                <input
                  id="password"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="confirm-password">Confirm Password</label>
                <input
                  id="confirm-password"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                />
              </div>

              {clientError ? <p className="required small" role="alert">{clientError}</p> : null}
              {serverError ? <ErrorRecoveryPanel error={serverError} title="Could not create account" /> : null}

              <button
                type="submit"
                className="button primary"
                disabled={busy || !password || !confirmPassword}
              >
                {busy ? 'Setting up account…' : 'Create Account & Accept'}
              </button>

              <hr style={{ margin: '1rem 0', borderColor: 'var(--border)' }} />

              <p className="muted small">
                Already have an account?{' '}
                <a
                  href="/"
                  onClick={(e) => {
                    e.preventDefault()
                    navigate('/')
                  }}
                >
                  Sign in first
                </a>{' '}
                to accept this invitation into your existing account.
              </p>
            </form>
          )}
        </div>
      )}
    </main>
  )
}
