import { useState, type FormEvent } from 'react'
import { request, resetCsrf } from '../api/client'
import type { Me } from '../api/types'
import { ErrorRecoveryPanel } from '../components/Feedback'
import { usePageHeading } from '../lib/focus'
import { navigate } from '../lib/router'

export function SignInPage({ onSignedIn }: { onSignedIn: (me: Me) => void }) {
  const heading = usePageHeading()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [mfaCode, setMfaCode] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      let me = await request<Me>('POST', '/auth/login', { body: { email, password } })
      resetCsrf() // The following MFA request must use the token rotated by login.
      if (mfaCode.trim()) {
        try {
          me = await request<Me>('POST', '/auth/mfa/verify', {
            body: { code: mfaCode.trim() },
            noAutoRetry: true,
          })
        } catch (mfaCaught) {
          setError(mfaCaught)
          setBusy(false)
          setMfaCode('')
          return
        }
      }
      resetCsrf()
      setPassword('')
      setMfaCode('')
      onSignedIn(me)
    } catch (caught) {
      setError(caught)
      setPassword('')
      setMfaCode('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main id="main" className="signin-layout" tabIndex={-1}>
      <section className="signin-intro" aria-label="About Recall Relay">
        <div className="brand"><span className="relay-mark" aria-hidden="true" /><span className="brand-name">Recall Relay</span></div>
        <p className="signin-statement">From recall notice<br />to next action.</p>
        <p>Compare your stock with public recalls, collect evidence, and record decisions in one place.</p>
        <div className="scan-field" aria-hidden="true"><span className="scan-axis" /><span className="scan-center" /></div>
      </section>
      <div className="signin-entry">
        <h1 ref={heading} tabIndex={-1}>
          Sign in to Recall Relay
        </h1>
        <p className="muted">Use your workspace account to continue.</p>
        <form className="card form" onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </div>
          <div className="field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
              <label htmlFor="password">Password</label>
              <a
                href="/forgot-password"
                className="small"
                onClick={(e) => {
                  e.preventDefault()
                  navigate('/forgot-password')
                }}
              >
                Forgot password?
              </a>
            </div>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="signin-mfa-code">
              Two-Factor Code <span className="muted small font-normal">(if you have one)</span>
            </label>
            <input
              id="signin-mfa-code"
              type="text"
              autoComplete="one-time-code"
              placeholder="6-digit TOTP code or recovery code"
              value={mfaCode}
              onChange={(event) => setMfaCode(event.target.value)}
            />
          </div>
          {error ? <ErrorRecoveryPanel error={error} title="Sign-in failed" /> : null}
          <button type="submit" className="button primary" disabled={busy || !email || !password}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </div>
    </main>
  )
}

export function WorkspacePicker({ me, onMeChange, onSignOut }: { me: Me; onMeChange: (me: Me) => void; onSignOut: () => void }) {
  const heading = usePageHeading()
  const [error, setError] = useState<unknown>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  async function choose(tenantId: string) {
    setBusyId(tenantId)
    setError(null)
    try {
      onMeChange(await request<Me>('POST', '/auth/select-tenant', { body: { tenant_id: tenantId } }))
    } catch (caught) {
      setError(caught)
    } finally {
      setBusyId(null)
    }
  }

  return (
    <main id="main" className="narrow" tabIndex={-1}>
      <h1 ref={heading} tabIndex={-1}>
        Choose a workspace
      </h1>
      <p className="muted">Signed in as {me.user.email}.</p>
      {me.memberships.length === 0 ? (
        <div className="state state-empty">
          <p className="state-title">You have no active workspace membership.</p>
          <p>Ask a workspace owner to restore your access.</p>
        </div>
      ) : (
        <ul className="workspace-list">
          {me.memberships.map((m) => (
            <li key={m.tenant_id} className="card">
              <div>
                <p className="state-title">{m.tenant_name}</p>
                <p className="muted small">
                  Roles: {m.roles.join(', ')} · {m.tenant_mode === 'demo' ? 'synthetic demo data' : 'live data'}
                </p>
              </div>
              <button
                type="button"
                className="button primary"
                onClick={() => choose(m.tenant_id)}
                disabled={busyId !== null}
                aria-label={`Open workspace ${m.tenant_name}`}
              >
                {busyId === m.tenant_id ? 'Opening…' : 'Open'}
              </button>
            </li>
          ))}
        </ul>
      )}
      {error ? <ErrorRecoveryPanel error={error} title="Could not open the workspace" /> : null}
      <button type="button" className="button link" onClick={onSignOut}>
        Sign out
      </button>
    </main>
  )
}
