// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { resetCsrf } from '../api/client'
import type { Me, Member, MembershipSummary, MfaSetupConfirmResult, MfaSetupStart, Page } from '../api/types'
import { MfaEnrollmentModal } from '../components/MfaEnrollmentModal'
import { ReauthModal } from '../components/ReauthModal'
import { InvitationAcceptPage } from './InvitationAcceptPage'
import { PasswordResetConfirmPage } from './PasswordResetConfirmPage'
import { MembersPage } from './MembersPage'
import { SecurityPage } from './SecurityPage'
import { SignInPage } from './SignIn'

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

const mockUser: Me['user'] = {
  id: 'usr-1',
  email: 'owner@example.test',
}

const mockWorkspace: MembershipSummary = {
  tenant_id: 'ten-1',
  tenant_name: 'Alpha Corp',
  tenant_slug: 'alpha-corp',
  tenant_mode: 'live',
  roles: ['owner', 'operator'],
}

const mockMe: Me = {
  user: mockUser,
  memberships: [mockWorkspace],
  selected_tenant_id: 'ten-1',
  mfa_verified: true,
}

beforeEach(() => {
  resetCsrf()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  resetCsrf()
})

describe('MFA Enrollment & Confirmation (MfaEnrollmentModal)', () => {
  const setupPayload: MfaSetupStart = {
    secret: 'JBSWY3DPEHPK3PXP',
    uri: 'otpauth://totp/RecallRelay:owner@example.test?secret=JBSWY3DPEHPK3PXP&issuer=RecallRelay',
  }

  const confirmPayload: MfaSetupConfirmResult = {
    recovery_codes: [
      'REC1-1111-2222',
      'REC2-3333-4444',
      'REC3-5555-6666',
      'REC4-7777-8888',
      'REC5-9999-0000',
      'REC6-AAAA-BBBB',
      'REC7-CCCC-DDDD',
      'REC8-EEEE-FFFF',
      'REC9-GGGG-HHHH',
      'REC0-IIII-JJJJ',
    ],
  }

  it('starts setup, presents secret and QR locally, confirms code, and displays recovery codes once with copy/download', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-mfa' }))
      }
      if (url === '/api/v1/auth/mfa/setup') {
        return Promise.resolve(json(200, setupPayload))
      }
      if (url === '/api/v1/auth/mfa/setup/confirm') {
        const body = JSON.parse(init.body as string)
        expect(body.code).toBe('123456')
        return Promise.resolve(json(200, confirmPayload))
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    // Mock clipboard
    const writeTextMock = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextMock },
      configurable: true,
    })

    const onComplete = vi.fn()
    const onCancel = vi.fn()

    render(
      <MfaEnrollmentModal
        me={mockUser}
        isReplacement={false}
        onComplete={onComplete}
        onCancel={onCancel}
      />,
    )

    // 1. Initial setup loads: verify secret and QR SVG are presented
    await waitFor(() => {
      expect(screen.getByText('JBSWY3DPEHPK3PXP')).toBeDefined()
    })
    expect(screen.getByText('Set up Two-Factor Authentication')).toBeDefined()
    // SVG element should be present
    expect(document.querySelector('svg')).not.toBeNull()

    // Copy secret
    const copySecretBtn = screen.getByRole('button', { name: 'Copy' })
    fireEvent.click(copySecretBtn)
    expect(writeTextMock).toHaveBeenCalledWith('JBSWY3DPEHPK3PXP')

    // 2. Submit confirmation code
    const codeInput = screen.getByLabelText('Verification Code')
    fireEvent.change(codeInput, { target: { value: '123456' } })

    const confirmBtn = screen.getByRole('button', { name: 'Activate Two-Factor Authentication' })
    fireEvent.click(confirmBtn)

    // 3. One-time recovery codes displayed
    await waitFor(() => {
      expect(screen.getByText('Emergency Recovery Codes')).toBeDefined()
    })
    expect(screen.getByText('REC1-1111-2222')).toBeDefined()
    expect(screen.getByText('REC0-IIII-JJJJ')).toBeDefined()

    // 4. Test Copy All Codes
    const copyCodesBtn = screen.getByText('Copy All Codes')
    fireEvent.click(copyCodesBtn)
    expect(writeTextMock).toHaveBeenCalledWith(confirmPayload.recovery_codes.join('\n'))

    // 5. Test Download Codes
    let downloadedBlobText: string | null = null
    const origCreateObjectURL = URL.createObjectURL
    const origRevokeObjectURL = URL.revokeObjectURL
    URL.createObjectURL = vi.fn().mockImplementation((blob: Blob) => {
      blob.text().then((t) => {
        downloadedBlobText = t
      })
      return 'blob:mock-url'
    })
    URL.revokeObjectURL = vi.fn()

    const downloadBtn = screen.getByText('Download Codes (.txt)')
    fireEvent.click(downloadBtn)
    expect(URL.createObjectURL).toHaveBeenCalled()
    await waitFor(() => {
      expect(downloadedBlobText).toContain('REC1-1111-2222')
    })

    // 6. Complete Setup is disabled until checkbox is checked
    const completeBtn = screen.getByRole('button', { name: 'Complete Setup' }) as HTMLButtonElement
    expect(completeBtn.disabled).toBe(true)

    const ackCheckbox = screen.getByLabelText(/I have securely copied or downloaded my recovery codes/)
    fireEvent.click(ackCheckbox)
    expect(completeBtn.disabled).toBe(false)

    // 7. Clicking Complete Setup triggers onComplete and clears state
    fireEvent.click(completeBtn)
    expect(onComplete).toHaveBeenCalledTimes(1)

    // Cleanup object URL mocks
    URL.createObjectURL = origCreateObjectURL
    URL.revokeObjectURL = origRevokeObjectURL
  })
})

describe('MFA Verification & Privileged Reauthentication', () => {
  it('performs sign-in with 2FA code calling /auth/login and /auth/mfa/verify', async () => {
    let loggedIn = false
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: loggedIn ? 'csrf-rotated' : 'csrf-login' }))
      }
      if (url === '/api/v1/auth/login') {
        loggedIn = true
        const body = JSON.parse(init.body as string)
        expect(body.email).toBe('user@example.test')
        expect(body.password).toBe('SecretPass123!')
        return Promise.resolve(
          json(200, {
            ...mockMe,
            mfa_verified: false,
          }),
        )
      }
      if (url === '/api/v1/auth/mfa/verify') {
        expect((init.headers as Record<string, string>)['X-CSRFToken']).toBe('csrf-rotated')
        const body = JSON.parse(init.body as string)
        expect(body.code).toBe('654321')
        return Promise.resolve(
          json(200, {
            ...mockMe,
            mfa_verified: true,
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    const onSignedIn = vi.fn()
    render(<SignInPage onSignedIn={onSignedIn} />)

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'user@example.test' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'SecretPass123!' } })
    fireEvent.change(screen.getByLabelText(/Two-Factor Code/), { target: { value: '654321' } })

    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    await waitFor(() => {
      expect(onSignedIn).toHaveBeenCalledTimes(1)
    })
    expect(onSignedIn.mock.calls[0][0].mfa_verified).toBe(true)
  })

  it('ReauthModal handles mfa_only mode with verification code', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-reauth' }))
      }
      if (url === '/api/v1/auth/mfa/verify') {
        const body = JSON.parse(init.body as string)
        expect(body.code).toBe('987654')
        return Promise.resolve(json(200, mockMe))
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    const onSuccess = vi.fn()
    const onCancel = vi.fn()

    render(
      <ReauthModal
        me={mockUser}
        mode="mfa_only"
        onSuccess={onSuccess}
        onCancel={onCancel}
      />,
    )

    expect(screen.getByText('Two-Factor Authentication Required')).toBeDefined()
    expect(screen.queryByLabelText('Current Password')).toBeNull()

    const codeInput = screen.getByLabelText('Verification Code')
    fireEvent.change(codeInput, { target: { value: '987654' } })
    fireEvent.click(screen.getByRole('button', { name: 'Verify & Continue' }))

    await waitFor(() => {
      expect(onSuccess).toHaveBeenCalledTimes(1)
    })
  })

  it('ReauthModal handles password_and_mfa mode satisfying 5-minute rule', async () => {
    const callOrder: string[] = []
    let loggedIn = false
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: loggedIn ? 'csrf-rotated' : 'csrf-reauth' }))
      }
      if (url === '/api/v1/auth/login') {
        callOrder.push('login')
        loggedIn = true
        const body = JSON.parse(init.body as string)
        expect(body.password).toBe('ReauthPass!')
        return Promise.resolve(json(200, mockMe))
      }
      if (url === '/api/v1/auth/mfa/verify') {
        expect((init.headers as Record<string, string>)['X-CSRFToken']).toBe('csrf-rotated')
        callOrder.push('mfa_verify')
        const body = JSON.parse(init.body as string)
        expect(body.code).toBe('112233')
        return Promise.resolve(json(200, mockMe))
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    const onSuccess = vi.fn()
    const onCancel = vi.fn()

    render(
      <ReauthModal
        me={mockUser}
        mode="password_and_mfa"
        onSuccess={onSuccess}
        onCancel={onCancel}
      />,
    )

    expect(screen.getByText('Confirm Identity & Reauthenticate')).toBeDefined()
    fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: 'ReauthPass!' } })
    fireEvent.change(screen.getByLabelText('Verification Code'), { target: { value: '112233' } })

    fireEvent.click(screen.getByRole('button', { name: 'Verify & Continue' }))

    await waitFor(() => {
      expect(onSuccess).toHaveBeenCalledTimes(1)
    })
    // Both endpoints called in sequence to refresh login_time and mfa_time within 5 minutes
    expect(callOrder).toEqual(['login', 'mfa_verify'])
  })
})

describe('Security Page (SecurityPage)', () => {
  it('displays session MFA verification state and allows session verification', async () => {
    const unverifiedMe: Me = {
      ...mockMe,
      mfa_verified: false,
    }

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-sec' }))
      }
      if (url === '/api/v1/auth/mfa/verify') {
        const body = JSON.parse(init.body as string)
        expect(body.code).toBe('555666')
        return Promise.resolve(
          json(200, {
            ...unverifiedMe,
            mfa_verified: true,
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    const onMeChange = vi.fn()
    render(<SecurityPage me={unverifiedMe} onMeChange={onMeChange} />)

    expect(screen.getByText('Not Verified')).toBeDefined()

    const codeInput = screen.getByLabelText('Verification Code')
    fireEvent.change(codeInput, { target: { value: '555666' } })
    fireEvent.click(screen.getByRole('button', { name: 'Verify Session' }))

    await waitFor(() => {
      expect(onMeChange).toHaveBeenCalledTimes(1)
    })
    expect(screen.getByText('Session verified successfully.')).toBeDefined()
  })

  it('opens factor replacement enrollment modal', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-sec' }))
      }
      if (url === '/api/v1/auth/mfa/setup') {
        return Promise.resolve(
          json(200, {
            secret: 'REPLACEKEY123456',
            uri: 'otpauth://totp/RecallRelay:owner@example.test?secret=REPLACEKEY123456&issuer=RecallRelay',
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<SecurityPage me={mockMe} onMeChange={vi.fn()} />)

    const replaceBtn = screen.getByRole('button', { name: 'Replace Authenticator Device' })
    fireEvent.click(replaceBtn)

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Replace Authenticator Device' })).toBeDefined()
    })
    expect(screen.getByText('REPLACEKEY123456')).toBeDefined()
  })
})

describe('Workspace Member Management (MembersPage)', () => {
  const memberList: Member[] = [
    {
      id: 'mem-owner',
      email: 'owner@example.test',
      roles: ['owner'],
      created_at: '2026-01-01T00:00:00Z',
      revoked_at: null,
    },
    {
      id: 'mem-other',
      email: 'operator@example.test',
      roles: ['operator'],
      created_at: '2026-02-01T00:00:00Z',
      revoked_at: null,
    },
  ]

  it('renders members list, disallows self-revocation, creates invitation, and confirms revocation', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-mem' }))
      }
      if (url === '/api/v1/members' && (!init.method || init.method === 'GET')) {
        const page: Page<Member> = {
          has_more: false,
          next_cursor: null,
          results: memberList,
        }
        return Promise.resolve(json(200, page))
      }
      if (url === '/api/v1/invitations' && init.method === 'POST') {
        const body = JSON.parse(init.body as string)
        expect(body.email).toBe('newcollab@example.test')
        expect(body.roles).toContain('operator')
        return Promise.resolve(
          json(201, {
            id: 'inv-1',
            email: body.email,
            roles: body.roles,
            tenant_id: 'ten-1',
            created_at: '2026-03-01T00:00:00Z',
            expires_at: '2026-03-08T00:00:00Z',
            accepted_at: null,
          }),
        )
      }
      if (url === '/api/v1/members/mem-other' && init.method === 'PATCH') {
        const body = JSON.parse(init.body as string)
        expect(body.revoked).toBe(true)
        return Promise.resolve(
          json(200, {
            ...memberList[1],
            revoked_at: '2026-03-01T12:00:00Z',
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<MembersPage me={mockMe} workspace={mockWorkspace} onMeChange={vi.fn()} />)

    // Wait for members list to load
    await waitFor(() => {
      expect(screen.getByText('owner@example.test')).toBeDefined()
      expect(screen.getByText('operator@example.test')).toBeDefined()
    })

    // Self-revocation protection: Owner user has '(You)' and 'Self' label, no revoke button
    expect(screen.getByText('(You)')).toBeDefined()
    expect(screen.getByText('Self')).toBeDefined()

    // 1. Create Invitation Flow
    const inviteBtn = screen.getByRole('button', { name: '+ Invite Member' })
    fireEvent.click(inviteBtn)

    expect(screen.getByRole('heading', { name: 'Invite to Alpha Corp' })).toBeDefined()
    const emailInput = screen.getByLabelText('Email Address')
    fireEvent.change(emailInput, { target: { value: 'newcollab@example.test' } })

    const sendInviteBtn = screen.getByRole('button', { name: 'Send Invitation' })
    fireEvent.click(sendInviteBtn)

    await waitFor(() => {
      expect(screen.getByText(/Invitation sent to newcollab@example.test/)).toBeDefined()
    })

    // Close invite modal
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))

    // 2. Revoke Member Flow
    const revokeBtn = screen.getByRole('button', { name: 'Revoke' })
    fireEvent.click(revokeBtn)

    // Revocation modal opens
    expect(screen.getByRole('heading', { name: 'Revoke Membership' })).toBeDefined()
    expect(screen.getByText(/Are you sure you want to revoke access for/)).toBeDefined()

    const confirmRevokeBtn = screen.getByRole('button', { name: 'Confirm Revocation' })
    fireEvent.click(confirmRevokeBtn)

    // PATCH /members/mem-other sent with revoked: true
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Revoke Membership' })).toBeNull()
    })
  })

  it('handles LAST_OWNER refusal with clear message and explanation', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-mem' }))
      }
      if (url === '/api/v1/members' && (!init.method || init.method === 'GET')) {
        return Promise.resolve(
          json(200, {
            has_more: false,
            next_cursor: null,
            results: memberList,
          }),
        )
      }
      if (url === '/api/v1/members/mem-other' && init.method === 'PATCH') {
        return Promise.resolve(
          json(403, {
            error: {
              code: 'LAST_OWNER',
              message: 'Cannot revoke the last recoverable owner.',
              request_id: 'req-last-owner',
              retryable: false,
              details: {},
            },
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<MembersPage me={mockMe} workspace={mockWorkspace} onMeChange={vi.fn()} />)

    await waitFor(() => {
      expect(screen.getByText('operator@example.test')).toBeDefined()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }))

    expect(screen.getByRole('heading', { name: 'Revoke Membership' })).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Revocation' }))

    // Expect clear last-owner refusal panel
    await waitFor(() => {
      expect(screen.getByText('Cannot Revoke Last Owner')).toBeDefined()
    })
    expect(screen.getByText(/Every workspace must retain at least one active owner with recoverable credentials/)).toBeDefined()
  })

  it('prompts reauthentication when invitation creation returns MFA_REQUIRED', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-mem' }))
      }
      if (url === '/api/v1/members') {
        return Promise.resolve(
          json(200, {
            has_more: false,
            next_cursor: null,
            results: memberList,
          }),
        )
      }
      if (url === '/api/v1/invitations' && init.method === 'POST') {
        return Promise.resolve(
          json(403, {
            error: {
              code: 'MFA_REQUIRED',
              message: 'MFA verification required to create invitations.',
              request_id: 'req-mfa-inv',
              retryable: false,
              details: {},
            },
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<MembersPage me={mockMe} workspace={mockWorkspace} onMeChange={vi.fn()} />)

    await waitFor(() => {
      expect(screen.getByText('owner@example.test')).toBeDefined()
    })

    fireEvent.click(screen.getByRole('button', { name: '+ Invite Member' }))
    fireEvent.change(screen.getByLabelText('Email Address'), { target: { value: 'invited@test.local' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send Invitation' }))

    await waitFor(() => {
      expect(screen.getByText('Two-Factor Authentication Required')).toBeDefined()
    })
  })

  it('launches ReauthModal when revocation requires reauthentication', async () => {
    let reauthPrompted = false
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-mem' }))
      }
      if (url === '/api/v1/members' && (!init.method || init.method === 'GET')) {
        return Promise.resolve(
          json(200, {
            has_more: false,
            next_cursor: null,
            results: memberList,
          }),
        )
      }
      if (url === '/api/v1/members/mem-other' && init.method === 'PATCH') {
        if (!reauthPrompted) {
          reauthPrompted = true
          return Promise.resolve(
            json(403, {
              error: {
                code: 'REAUTHENTICATION_REQUIRED',
                message: 'Recent password and MFA reauthentication required for this privileged action.',
                request_id: 'req-reauth-1',
                retryable: false,
                details: {},
              },
            }),
          )
        }
        return Promise.resolve(json(200, { ...memberList[1], revoked_at: '2026-03-01T12:00:00Z' }))
      }
      if (url === '/api/v1/auth/login') {
        return Promise.resolve(json(200, mockMe))
      }
      if (url === '/api/v1/auth/mfa/verify') {
        return Promise.resolve(json(200, mockMe))
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<MembersPage me={mockMe} workspace={mockWorkspace} onMeChange={vi.fn()} />)

    await waitFor(() => {
      expect(screen.getByText('operator@example.test')).toBeDefined()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Revocation' }))

    // Reauth modal should be triggered
    await waitFor(() => {
      expect(screen.getByText('Confirm Identity & Reauthenticate')).toBeDefined()
    })
  })

  it('renders owner privileges required when current user is not an owner', () => {
    const operatorWorkspace: MembershipSummary = {
      tenant_id: 'ten-2',
      tenant_name: 'Beta Corp',
      tenant_slug: 'beta-corp',
      tenant_mode: 'live',
      roles: ['operator'],
    }

    render(<MembersPage me={mockMe} workspace={operatorWorkspace} onMeChange={vi.fn()} />)

    expect(screen.getByText('Owner Privileges Required')).toBeDefined()
    expect(screen.getByText(/You must have the Owner role in/)).toBeDefined()
    expect(screen.queryByRole('button', { name: '+ Invite Member' })).toBeNull()
  })
})

describe('Sensitive State Protection', () => {
  it('clears password and verification code on submission failure in ReauthModal', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/v1/auth/csrf') {
        return Promise.resolve(json(200, { csrf_token: 'csrf-reauth' }))
      }
      if (url === '/api/v1/auth/login') {
        return Promise.resolve(
          json(401, {
            error: {
              code: 'AUTHENTICATION_FAILED',
              message: 'Invalid email or password.',
              request_id: 'req-bad-pass',
              retryable: false,
              details: {},
            },
          }),
        )
      }
      return Promise.resolve(json(404, {}))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <ReauthModal
        me={mockUser}
        mode="password_and_mfa"
        onSuccess={vi.fn()}
        onCancel={vi.fn()}
      />,
    )

    const passInput = screen.getByLabelText('Current Password') as HTMLInputElement
    const codeInput = screen.getByLabelText('Verification Code') as HTMLInputElement

    fireEvent.change(passInput, { target: { value: 'WrongPassword' } })
    fireEvent.change(codeInput, { target: { value: '123456' } })

    fireEvent.click(screen.getByRole('button', { name: 'Verify & Continue' }))

    await waitFor(() => {
      expect(screen.getByText('Invalid email or password.')).toBeDefined()
    })

    // Both password and code fields must be reset immediately
    expect(passInput.value).toBe('')
    expect(codeInput.value).toBe('')
  })
})


describe('Account email links', () => {
  afterEach(() => {
    window.location.hash = ''
  })

  it('opens the invitation form from a fragment token', () => {
    window.location.hash = 'token=synthetic-invitation'
    render(<InvitationAcceptPage me={null} onSessionRefresh={vi.fn()} onSignOut={vi.fn()} />)
    expect(screen.getByRole('heading', { name: 'Join Workspace' })).toBeTruthy()
  })

  it('opens the password reset form from a fragment token', () => {
    window.location.hash = 'token=synthetic-reset'
    render(<PasswordResetConfirmPage />)
    expect(screen.queryByText('Missing reset token')).toBeNull()
    expect(screen.getByRole('button', { name: 'Update Password' })).toBeTruthy()
  })
})
