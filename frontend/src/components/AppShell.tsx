import { useState, type FormEvent, type ReactNode } from 'react'
import { request } from '../api/client'
import type { Me, MembershipSummary } from '../api/types'
import { navigate, usePath } from '../lib/router'
import { Link } from './Link'
import { DemoDataBadge } from './Badges'
import { ErrorRecoveryPanel } from './Feedback'
import { FeedStatusBanner } from './FeedStatusBanner'
import { NotificationIndicator } from './NotificationIndicator'

type Props = {
  me: Me
  workspace: MembershipSummary
  onMeChange: (me: Me) => void
  onSignOut: () => void
  children: ReactNode
}

export function AppShell({ me, workspace, onMeChange, onSignOut, children }: Props) {
  const path = usePath()
  const inCases = path === '/' || path === '/cases' || path.startsWith('/cases/')
  return (
    <div className="app-frame">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <aside className="app-header">
        <Link className="brand" to="/cases">
          <span className="relay-mark" aria-hidden="true" />
          <span className="brand-name">Recall Relay</span>
        </Link>
        <nav aria-label="Main">
          <Link to="/cases" aria-current={inCases ? 'page' : undefined}>
            <span className="nav-glyph" aria-hidden="true">▤</span> Review queue
          </Link>
          <Link to="/tasks" aria-current={path === '/tasks' ? 'page' : undefined}>
            <span className="nav-glyph" aria-hidden="true">✓</span> My tasks
          </Link>
          {workspace.roles.includes('operator') ? (
            <Link to="/import" aria-current={path === '/import' ? 'page' : undefined}>
              <span className="nav-glyph" aria-hidden="true">↑</span> Import stock
            </Link>
          ) : null}
        </nav>
        <div className="rail-footer"><DemoDataBadge mode={workspace.tenant_mode} /></div>
      </aside>
      <div className="app-workspace">
        <header className="workspace-bar">
          <TenantSwitcher key={workspace.tenant_id} me={me} workspace={workspace} onMeChange={onMeChange} />
          <div className="account">
            <NotificationIndicator workspace={workspace} />
            <details
              key={path}
              className="account-menu"
              onKeyDown={(event) => {
                if (event.key !== 'Escape' || !event.currentTarget.open) return
                event.currentTarget.open = false
                event.currentTarget.querySelector('summary')?.focus()
              }}
            >
              <summary>Account</summary>
              <div className="account-sheet">
                <p className="small" title="Signed-in account"><strong>{me.user.email}</strong></p>
                <p className="muted small">{workspace.roles.join(', ')}</p>
                {workspace.roles.includes('owner') ? <Link to="/members">Members</Link> : null}
                <Link to="/security">Security · {me.mfa_verified ? '2FA verified' : '2FA unverified'}</Link>
                <button type="button" className="button link" onClick={onSignOut}>Sign out</button>
              </div>
            </details>
          </div>
        </header>
        <div className="feed-slot">
          <FeedStatusBanner key={workspace.tenant_id} tenantId={workspace.tenant_id} />
        </div>
        <main id="main" tabIndex={-1}>
          {children}
        </main>
      </div>
    </div>
  )
}

function TenantSwitcher({ me, workspace, onMeChange }: Omit<Props, 'children' | 'onSignOut'>) {
  const [choice, setChoice] = useState(workspace.tenant_id)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  if (me.memberships.length < 2) {
    return <span className="workspace-name">{workspace.tenant_name}</span>
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const updated = await request<Me>('POST', '/auth/select-tenant', { body: { tenant_id: choice } })
      onMeChange(updated)
      navigate('/cases')
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="tenant-switcher" onSubmit={submit}>
      <label htmlFor="workspace-select">Workspace</label>
      <select id="workspace-select" value={choice} onChange={(event) => setChoice(event.target.value)}>
        {me.memberships.map((m) => (
          <option key={m.tenant_id} value={m.tenant_id}>
            {m.tenant_name}
          </option>
        ))}
      </select>
      <button type="submit" className="button secondary" disabled={busy || choice === workspace.tenant_id}>
        Switch
      </button>
      {error ? <ErrorRecoveryPanel error={error} title="Could not switch workspace" /> : null}
    </form>
  )
}
