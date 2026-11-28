import { useState, type FormEvent } from 'react'
import { request } from '../api/client'
import type { Me } from '../api/types'
import { ErrorRecoveryPanel } from '../components/Feedback'
import { MfaEnrollmentModal } from '../components/MfaEnrollmentModal'
import { usePageHeading } from '../lib/focus'

export function SecurityPage({
  me,
  onMeChange,
}: {
  me: Me
  onMeChange: (me: Me) => void
}) {
  const heading = usePageHeading()
  const [showEnrollModal, setShowEnrollModal] = useState(false)
  const [isReplacement, setIsReplacement] = useState(false)

  // Verify session state
  const [verifyCode, setVerifyCode] = useState('')
  const [verifyBusy, setVerifyBusy] = useState(false)
  const [verifyError, setVerifyError] = useState<unknown>(null)
  const [verifySuccess, setVerifySuccess] = useState(false)

  async function handleVerify(event: FormEvent) {
    event.preventDefault()
    if (!verifyCode.trim()) return

    setVerifyBusy(true)
    setVerifyError(null)
    setVerifySuccess(false)
    try {
      const updatedMe = await request<Me>('POST', '/auth/mfa/verify', {
        body: { code: verifyCode.trim() },
        noAutoRetry: true,
      })
      setVerifyCode('')
      setVerifySuccess(true)
      onMeChange(updatedMe)
    } catch (caught) {
      setVerifyError(caught)
      setVerifyCode('')
    } finally {
      setVerifyBusy(false)
    }
  }

  async function refreshMe() {
    try {
      const updated = await request<Me>('GET', '/auth/me')
      onMeChange(updated)
    } catch {
      // Ignore
    }
  }

  return (
    <main id="main" className="narrow" tabIndex={-1}>
      <h1 ref={heading} tabIndex={-1}>
        Account Security & MFA
      </h1>

      <div className="card">
        <p className="state-title">Two-Factor Authentication (2FA)</p>
        <p className="muted small">
          Two-factor authentication protects your account by requiring a 6-digit TOTP verification code from an
          authenticator app (such as Google Authenticator, 1Password, or Authy) or a single-use recovery code.
        </p>

        <div style={{ margin: '1rem 0' }}>
          <p>
            Status in current session:{' '}
            {me.mfa_verified ? (
              <strong style={{ color: 'var(--demo-fg)' }}>Verified</strong>
            ) : (
              <strong style={{ color: 'var(--ambiguous-fg)' }}>Not Verified</strong>
            )}
          </p>
        </div>

        {!me.mfa_verified ? (
          <form onSubmit={handleVerify} noValidate className="form" style={{ marginTop: '1rem', borderTop: '1px solid var(--border)', paddingTop: '1rem' }}>
            <p className="small">
              If you have already set up an authenticator device, verify your session below:
            </p>
            <div className="field">
              <label htmlFor="security-verify-code">Verification Code</label>
              <input
                id="security-verify-code"
                type="text"
                autoComplete="one-time-code"
                placeholder="6-digit code or 16-char recovery code"
                required
                value={verifyCode}
                onChange={(e) => setVerifyCode(e.target.value)}
              />
            </div>

            {verifySuccess ? (
              <p className="state-title" style={{ color: 'var(--demo-fg)' }}>
                Session verified successfully.
              </p>
            ) : null}
            {verifyError ? <ErrorRecoveryPanel error={verifyError} title="Verification failed" /> : null}

            <button
              type="submit"
              className="button primary"
              disabled={verifyBusy || !verifyCode.trim()}
            >
              {verifyBusy ? 'Verifying…' : 'Verify Session'}
            </button>
          </form>
        ) : null}

        <hr style={{ margin: '1.5rem 0', borderColor: 'var(--border)' }} />

        <div>
          <p className="state-title">Authenticator Device Management</p>
          <p className="muted small">
            Configure or replace the TOTP device linked to your account. Replacing an existing factor requires
            recent password and MFA verification within the last 5 minutes.
          </p>

          <div style={{ display: 'flex', gap: '0.75rem', marginTop: '1rem', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="button primary"
              onClick={() => {
                setIsReplacement(false)
                setShowEnrollModal(true)
              }}
            >
              Set Up Authenticator App
            </button>
            <button
              type="button"
              className="button secondary"
              onClick={() => {
                setIsReplacement(true)
                setShowEnrollModal(true)
              }}
            >
              Replace Authenticator Device
            </button>
          </div>
        </div>
      </div>

      {showEnrollModal ? (
        <MfaEnrollmentModal
          me={me.user}
          isReplacement={isReplacement}
          onComplete={() => {
            setShowEnrollModal(false)
            refreshMe()
          }}
          onCancel={() => setShowEnrollModal(false)}
        />
      ) : null}
    </main>
  )
}
