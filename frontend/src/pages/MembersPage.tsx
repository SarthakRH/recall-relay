import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, request } from '../api/client'
import type { Me, Member, MembershipSummary, Page, Role } from '../api/types'
import { ErrorRecoveryPanel, LoadingState } from '../components/Feedback'
import { ReauthModal } from '../components/ReauthModal'
import { usePageHeading } from '../lib/focus'

export function MembersPage({
  me,
  workspace,
}: {
  me: Me
  workspace: MembershipSummary
  onMeChange: (me: Me) => void
}) {
  const heading = usePageHeading()
  const isOwner = workspace.roles.includes('owner')

  const [members, setMembers] = useState<Member[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)

  // Invitation state
  const [showInviteModal, setShowInviteModal] = useState(false)
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteRoles, setInviteRoles] = useState<Role[]>(['operator'])
  const [inviteBusy, setInviteBusy] = useState(false)
  const [inviteError, setInviteError] = useState<unknown>(null)
  const [inviteSuccess, setInviteSuccess] = useState<string | null>(null)

  // Revocation state
  const [revokeTarget, setRevokeTarget] = useState<Member | null>(null)
  const [revokeBusy, setRevokeBusy] = useState(false)
  const [revokeError, setRevokeError] = useState<unknown>(null)

  // Reauthentication state
  const [reauthMode, setReauthMode] = useState<'mfa_only' | 'password_and_mfa' | null>(null)
  const [pendingAction, setPendingAction] = useState<'invite' | 'revoke' | null>(null)

  async function loadMembers() {
    setLoading(true)
    setError(null)
    try {
      const page = await request<Page<Member>>('GET', '/members')
      setMembers(page.results)
    } catch (caught) {
      setError(caught)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    let active = true
    if (!isOwner) return

    request<Page<Member>>('GET', '/members').then(
      (page) => active && setMembers(page.results),
      (caught) => active && setError(caught),
    ).finally(() => active && setLoading(false))

    return () => {
      active = false
    }
  }, [isOwner, workspace.tenant_id])

  async function handleSendInvite(event: FormEvent) {
    event.preventDefault()
    if (!inviteEmail.trim() || inviteRoles.length === 0) return

    setInviteBusy(true)
    setInviteError(null)
    setInviteSuccess(null)
    try {
      await request('POST', '/invitations', {
        body: { email: inviteEmail.trim(), roles: inviteRoles },
        noAutoRetry: true,
      })
      setInviteSuccess(`Invitation sent to ${inviteEmail.trim()}.`)
      setInviteEmail('')
      setInviteRoles(['operator'])
      loadMembers()
    } catch (caught) {
      if (caught instanceof ApiError) {
        if (caught.code === 'REAUTHENTICATION_REQUIRED') {
          setPendingAction('invite')
          setReauthMode('password_and_mfa')
          return
        }
        if (caught.code === 'MFA_REQUIRED') {
          setPendingAction('invite')
          setReauthMode('mfa_only')
          return
        }
      }
      setInviteError(caught)
    } finally {
      setInviteBusy(false)
    }
  }

  async function handleConfirmRevoke() {
    if (!revokeTarget) return

    setRevokeBusy(true)
    setRevokeError(null)
    try {
      await request('PATCH', `/members/${revokeTarget.id}`, {
        body: { revoked: true },
        noAutoRetry: true,
      })
      setRevokeTarget(null)
      loadMembers()
    } catch (caught) {
      if (caught instanceof ApiError) {
        if (caught.code === 'REAUTHENTICATION_REQUIRED') {
          setPendingAction('revoke')
          setReauthMode('password_and_mfa')
          return
        }
        if (caught.code === 'MFA_REQUIRED') {
          setPendingAction('revoke')
          setReauthMode('mfa_only')
          return
        }
      }
      setRevokeError(caught)
    } finally {
      setRevokeBusy(false)
    }
  }

  function toggleRole(role: Role) {
    setInviteRoles((current) =>
      current.includes(role)
        ? current.length > 1
          ? current.filter((r) => r !== role)
          : current
        : [...current, role],
    )
  }

  if (!isOwner) {
    return (
      <main id="main" tabIndex={-1}>
        <h1 ref={heading} tabIndex={-1}>
          Workspace Members
        </h1>
        <div className="card">
          <p className="state-title">Owner Privileges Required</p>
          <p className="muted">
            You must have the Owner role in <strong>{workspace.tenant_name}</strong> to view and manage workspace members.
          </p>
        </div>
      </main>
    )
  }

  return (
    <main id="main" tabIndex={-1}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '1rem' }}>
        <div>
          <h1 ref={heading} tabIndex={-1}>
            Members & Access
          </h1>
          <p className="muted">
            Manage workspace members and invitations for <strong>{workspace.tenant_name}</strong>.
          </p>
        </div>
        <button
          type="button"
          className="button primary"
          onClick={() => {
            setInviteError(null)
            setInviteSuccess(null)
            setShowInviteModal(true)
          }}
        >
          + Invite Member
        </button>
      </div>

      {loading ? (
        <LoadingState label="Loading members…" />
      ) : error ? (
        <ErrorRecoveryPanel error={error} title="Could not load members" onRetry={loadMembers} />
      ) : (
        <div className="card" style={{ overflowX: 'auto', padding: 0 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--bg)' }}>
                <th style={{ padding: '0.75rem 1rem' }}>Member</th>
                <th style={{ padding: '0.75rem 1rem' }}>Roles</th>
                <th style={{ padding: '0.75rem 1rem' }}>Status</th>
                <th style={{ padding: '0.75rem 1rem' }}>Joined</th>
                <th style={{ padding: '0.75rem 1rem', textAlign: 'right' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {members.map((m) => {
                const isSelf = m.email === me.user.email
                const isRevoked = !!m.revoked_at

                return (
                  <tr key={m.id} style={{ borderBottom: '1px solid var(--border)' }}>
                    <td style={{ padding: '0.75rem 1rem' }}>
                      <strong>{m.email}</strong>
                      {isSelf ? <span className="muted small"> (You)</span> : null}
                    </td>
                    <td style={{ padding: '0.75rem 1rem' }}>
                      <span className="small">{m.roles.join(', ')}</span>
                    </td>
                    <td style={{ padding: '0.75rem 1rem' }}>
                      {isRevoked ? (
                        <span style={{ color: 'var(--conflict-fg)', fontWeight: 600 }}>Revoked</span>
                      ) : (
                        <span style={{ color: 'var(--demo-fg)', fontWeight: 600 }}>Active</span>
                      )}
                    </td>
                    <td style={{ padding: '0.75rem 1rem', fontSize: '0.9rem' }} className="muted">
                      {new Date(m.created_at).toLocaleDateString()}
                    </td>
                    <td style={{ padding: '0.75rem 1rem', textAlign: 'right' }}>
                      {isRevoked ? (
                        <span className="muted small">Access revoked</span>
                      ) : isSelf ? (
                        <span className="muted small" title="You cannot revoke your own membership">
                          Self
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="button secondary small"
                          onClick={() => {
                            setRevokeError(null)
                            setRevokeTarget(m)
                          }}
                        >
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Invite Member Modal */}
      {showInviteModal ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="invite-title">
          <div className="card modal-content" style={{ maxWidth: '30rem', margin: '2rem auto' }}>
            <h2 id="invite-title">Invite to {workspace.tenant_name}</h2>
            <form onSubmit={handleSendInvite} noValidate className="form">
              <div className="field">
                <label htmlFor="invite-email">Email Address</label>
                <input
                  id="invite-email"
                  type="email"
                  required
                  placeholder="collaborator@example.com"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                />
              </div>

              <div className="field">
                <label>Roles</label>
                <p className="muted small">Select at least one workspace role.</p>
                <div style={{ display: 'grid', gap: '0.5rem', marginTop: '0.25rem' }}>
                  <label className="field checkbox">
                    <input
                      type="checkbox"
                      checked={inviteRoles.includes('operator')}
                      onChange={() => toggleRole('operator')}
                    />
                    <span>
                      <strong>Operator</strong> — Inspect, import, and propose resolutions
                    </span>
                  </label>
                  <label className="field checkbox">
                    <input
                      type="checkbox"
                      checked={inviteRoles.includes('reviewer')}
                      onChange={() => toggleRole('reviewer')}
                    />
                    <span>
                      <strong>Reviewer</strong> — Approve holds and manage case lifecycle (requires MFA)
                    </span>
                  </label>
                  <label className="field checkbox">
                    <input
                      type="checkbox"
                      checked={inviteRoles.includes('owner')}
                      onChange={() => toggleRole('owner')}
                    />
                    <span>
                      <strong>Owner</strong> — Workspace administration and member management (requires MFA)
                    </span>
                  </label>
                </div>
              </div>

              {inviteSuccess ? <p className="state-title" style={{ color: 'var(--demo-fg)' }}>{inviteSuccess}</p> : null}
              {inviteError ? <ErrorRecoveryPanel error={inviteError} title="Invitation failed" /> : null}

              <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'flex-end', marginTop: '1rem' }}>
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setShowInviteModal(false)}
                  disabled={inviteBusy}
                >
                  Close
                </button>
                <button
                  type="submit"
                  className="button primary"
                  disabled={inviteBusy || !inviteEmail.trim() || inviteRoles.length === 0}
                >
                  {inviteBusy ? 'Sending…' : 'Send Invitation'}
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}

      {/* Revoke Confirmation Modal */}
      {revokeTarget ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="revoke-title">
          <div className="card modal-content" style={{ maxWidth: '30rem', margin: '2rem auto' }}>
            <h2 id="revoke-title">Revoke Membership</h2>
            <p>
              Are you sure you want to revoke access for <strong>{revokeTarget.email}</strong>?
            </p>
            <p className="muted small">
              This will immediately disable their access to <strong>{workspace.tenant_name}</strong>. Their historical actions and audits will be preserved.
            </p>

            {revokeError instanceof ApiError && (revokeError.code === 'LAST_OWNER' || revokeError.message.includes('last recoverable owner')) ? (
              <div className="error-panel" role="alert">
                <p className="error-title">Cannot Revoke Last Owner</p>
                <p>
                  Every workspace must retain at least one active owner with recoverable credentials.
                  To revoke this owner, invite or promote another owner first.
                </p>
              </div>
            ) : revokeError ? (
              <ErrorRecoveryPanel error={revokeError} title="Revocation failed" />
            ) : null}

            <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'flex-end', marginTop: '1.5rem' }}>
              <button
                type="button"
                className="button secondary"
                onClick={() => setRevokeTarget(null)}
                disabled={revokeBusy}
              >
                Cancel
              </button>
              <button
                type="button"
                className="button"
                style={{ background: 'var(--conflict-fg)', color: '#fff', borderColor: 'var(--conflict-fg)' }}
                onClick={handleConfirmRevoke}
                disabled={revokeBusy}
              >
                {revokeBusy ? 'Revoking…' : 'Confirm Revocation'}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Reauthentication Modal */}
      {reauthMode ? (
        <ReauthModal
          me={me.user}
          mode={reauthMode}
          onSuccess={() => {
            setReauthMode(null)
            if (pendingAction === 'invite') {
              handleSendInvite(new Event('submit') as unknown as FormEvent)
            } else if (pendingAction === 'revoke') {
              handleConfirmRevoke()
            }
            setPendingAction(null)
          }}
          onCancel={() => {
            setReauthMode(null)
            setPendingAction(null)
          }}
        />
      ) : null}
    </main>
  )
}
