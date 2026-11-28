import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, request } from '../api/client'
import type { Me, MfaSetupConfirmResult, MfaSetupStart } from '../api/types'
import { renderQrSvg } from '../lib/qr'
import { ErrorRecoveryPanel } from './Feedback'
import { ReauthModal } from './ReauthModal'

export function MfaEnrollmentModal({
  me,
  isReplacement,
  onComplete,
  onCancel,
}: {
  me: Me['user']
  isReplacement: boolean
  onComplete: () => void
  onCancel: () => void
}) {
  const [setupData, setSetupData] = useState<MfaSetupStart | null>(null)
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null)
  const [confirmCode, setConfirmCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [copiedSecret, setCopiedSecret] = useState(false)
  const [copiedCodes, setCopiedCodes] = useState(false)
  const [savedCodesChecked, setSavedCodesChecked] = useState(false)
  const [reauthMode, setReauthMode] = useState<'mfa_only' | 'password_and_mfa' | null>(null)

  useEffect(() => {
    let active = true
    async function startSetup() {
      setBusy(true)
      setError(null)
      try {
        const data = await request<MfaSetupStart>('POST', '/auth/mfa/setup', { noAutoRetry: true })
        if (active) setSetupData(data)
      } catch (caught) {
        if (!active) return
        if (caught instanceof ApiError) {
          if (caught.code === 'REAUTHENTICATION_REQUIRED') {
            setReauthMode('password_and_mfa')
            return
          }
          if (caught.code === 'MFA_REQUIRED') {
            setReauthMode('mfa_only')
            return
          }
        }
        setError(caught)
      } finally {
        if (active) setBusy(false)
      }
    }

    startSetup()
    return () => {
      active = false
    }
  }, [reauthMode])

  async function handleConfirm(event: FormEvent) {
    event.preventDefault()
    if (!confirmCode.trim()) return

    setBusy(true)
    setError(null)
    try {
      const res = await request<MfaSetupConfirmResult>('POST', '/auth/mfa/setup/confirm', {
        body: { code: confirmCode.trim() },
        noAutoRetry: true,
      })
      // Clear confirmation code and sensitive setup secret from component state
      setConfirmCode('')
      setSetupData(null)
      setRecoveryCodes(res.recovery_codes)
    } catch (caught) {
      if (caught instanceof ApiError) {
        if (caught.code === 'REAUTHENTICATION_REQUIRED') {
          setReauthMode('password_and_mfa')
          return
        }
        if (caught.code === 'MFA_REQUIRED') {
          setReauthMode('mfa_only')
          return
        }
      }
      setError(caught)
      setConfirmCode('')
    } finally {
      setBusy(false)
    }
  }

  function copySecret() {
    if (!setupData) return
    navigator.clipboard.writeText(setupData.secret)
    setCopiedSecret(true)
    setTimeout(() => setCopiedSecret(false), 2000)
  }

  function copyRecoveryCodes() {
    if (!recoveryCodes) return
    navigator.clipboard.writeText(recoveryCodes.join('\n'))
    setCopiedCodes(true)
    setTimeout(() => setCopiedCodes(false), 2000)
  }

  function downloadRecoveryCodes() {
    if (!recoveryCodes) return
    const text = [
      'Recall Relay Emergency Recovery Codes',
      `Account: ${me.email}`,
      `Generated: ${new Date().toISOString()}`,
      '',
      'Keep these backup codes safe. Each code can only be used once.',
      '',
      ...recoveryCodes.map((c, i) => `${i + 1}. ${c}`),
    ].join('\n')

    const blob = new Blob([text], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'recall-relay-recovery-codes.txt'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  function handleFinish() {
    // Clear all sensitive codes before unmounting
    setRecoveryCodes(null)
    setSetupData(null)
    onComplete()
  }

  function handleCancel() {
    setRecoveryCodes(null)
    setSetupData(null)
    onCancel()
  }

  if (reauthMode) {
    return (
      <ReauthModal
        me={me}
        mode={reauthMode}
        onSuccess={() => setReauthMode(null)}
        onCancel={handleCancel}
      />
    )
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="mfa-enroll-title">
      <div className="card modal-content" style={{ maxWidth: '34rem', margin: '2rem auto' }}>
        <h2 id="mfa-enroll-title">
          {recoveryCodes
            ? 'Emergency Recovery Codes'
            : isReplacement
              ? 'Replace Authenticator Device'
              : 'Set up Two-Factor Authentication'}
        </h2>

        {recoveryCodes ? (
          <div className="form">
            <div className="state state-empty" style={{ borderLeft: '4px solid var(--accent)', margin: '0.5rem 0' }}>
              <p className="state-title">Save your recovery codes</p>
              <p className="small">
                These recovery codes will be shown <strong>only once</strong>. If you ever lose access to your
                authenticator app, you will need one of these codes to sign in.
              </p>
            </div>

            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(2, 1fr)',
                gap: '0.5rem',
                background: 'var(--bg)',
                padding: '1rem',
                borderRadius: '6px',
                fontFamily: 'monospace',
                fontSize: '0.95rem',
              }}
            >
              {recoveryCodes.map((code) => (
                <div key={code} style={{ padding: '0.25rem 0.5rem' }}>
                  {code}
                </div>
              ))}
            </div>

            <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', marginTop: '0.5rem' }}>
              <button type="button" className="button secondary" onClick={copyRecoveryCodes}>
                {copiedCodes ? 'Copied!' : 'Copy All Codes'}
              </button>
              <button type="button" className="button secondary" onClick={downloadRecoveryCodes}>
                Download Codes (.txt)
              </button>
            </div>

            <div className="field checkbox" style={{ marginTop: '1rem' }}>
              <input
                id="saved-codes-check"
                type="checkbox"
                checked={savedCodesChecked}
                onChange={(e) => setSavedCodesChecked(e.target.checked)}
              />
              <label htmlFor="saved-codes-check">
                I have securely copied or downloaded my recovery codes.
              </label>
            </div>

            <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '1rem' }}>
              <button
                type="button"
                className="button primary"
                disabled={!savedCodesChecked}
                onClick={handleFinish}
              >
                Complete Setup
              </button>
            </div>
          </div>
        ) : setupData ? (
          <form onSubmit={handleConfirm} noValidate className="form">
            <p className="muted small">
              Scan the QR code below using your authenticator app (Google Authenticator, 1Password, Authy, etc.),
              or manually enter the secret key.
            </p>

            <div
              style={{
                display: 'flex',
                justifyContent: 'center',
                background: '#ffffff',
                padding: '1rem',
                borderRadius: '8px',
                color: '#000000',
              }}
              dangerouslySetInnerHTML={{ __html: renderQrSvg(setupData.uri, 5, 2) }}
            />

            <div className="field">
              <label>Manual Entry Secret Key</label>
              <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                <code
                  style={{
                    background: 'var(--bg)',
                    padding: '0.5rem 0.75rem',
                    borderRadius: '6px',
                    letterSpacing: '0.1em',
                    fontWeight: 600,
                  }}
                >
                  {setupData.secret}
                </code>
                <button type="button" className="button secondary small" onClick={copySecret}>
                  {copiedSecret ? 'Copied!' : 'Copy'}
                </button>
              </div>
            </div>

            <div className="field">
              <label htmlFor="confirm-totp-code">Verification Code</label>
              <p className="muted small">
                Enter the 6-digit code shown in your authenticator app to confirm setup.
              </p>
              <input
                id="confirm-totp-code"
                type="text"
                autoComplete="one-time-code"
                placeholder="123456"
                required
                value={confirmCode}
                onChange={(e) => setConfirmCode(e.target.value)}
              />
            </div>

            {error ? <ErrorRecoveryPanel error={error} title="Confirmation failed" /> : null}

            <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'flex-end', marginTop: '1rem' }}>
              <button type="button" className="button secondary" onClick={handleCancel} disabled={busy}>
                Cancel
              </button>
              <button
                type="submit"
                className="button primary"
                disabled={busy || !confirmCode.trim()}
              >
                {busy ? 'Verifying…' : 'Activate Two-Factor Authentication'}
              </button>
            </div>
          </form>
        ) : (
          <div>
            {error ? <ErrorRecoveryPanel error={error} title="Could not start setup" /> : <p>Loading setup…</p>}
            <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '1rem' }}>
              <button type="button" className="button secondary" onClick={handleCancel}>
                Close
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
