import { afterEach, describe, expect, it, vi } from 'vitest'
import { request, resetCsrf } from './client'
import type { InvitationAcceptResult, PasswordResetResponse } from './types'

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetCsrf()
})

describe('Identity Lifecycle API client interactions', () => {
  it('accepts an invitation for an existing account with token only', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-1' }))
      .mockResolvedValueOnce(
        json(200, {
          message: 'Invitation accepted successfully.',
          user_id: 'usr-123',
          email: 'user@example.test',
          tenant_id: 'ten-456',
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    const result = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
      body: { token: 'sample-invitation-token' },
    })

    expect(result.email).toBe('user@example.test')
    expect(result.tenant_id).toBe('ten-456')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const acceptCall = fetchMock.mock.calls[1]
    expect(acceptCall[0]).toBe('/api/v1/invitations/accept')
    expect(JSON.parse(acceptCall[1].body)).toEqual({ token: 'sample-invitation-token' })
  })

  it('accepts an invitation for a new account with token and password', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-2' }))
      .mockResolvedValueOnce(
        json(200, {
          message: 'Invitation accepted successfully.',
          user_id: 'usr-789',
          email: 'newbie@example.test',
          tenant_id: 'ten-456',
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    const result = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
      body: { token: 'sample-token', password: 'New-Strong-Password-123!' },
    })

    expect(result.email).toBe('newbie@example.test')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const acceptCall = fetchMock.mock.calls[1]
    expect(JSON.parse(acceptCall[1].body)).toEqual({
      token: 'sample-token',
      password: 'New-Strong-Password-123!',
    })
  })

  it('handles MFA_REQUIRED rejection and allows subsequent mfa verify', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-3' }))
      .mockResolvedValueOnce(
        json(403, {
          error: {
            code: 'MFA_REQUIRED',
            message: 'MFA verification required to accept this invitation.',
            request_id: 'req-1',
            retryable: false,
            details: {},
          },
        }),
      )
      .mockResolvedValueOnce(json(200, { ok: true })) // mfa verify
      .mockResolvedValueOnce(
        json(200, {
          message: 'Invitation accepted successfully.',
          user_id: 'usr-mfa',
          email: 'mfa@example.test',
          tenant_id: 'ten-456',
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    // First attempt rejected with MFA_REQUIRED
    await expect(
      request<InvitationAcceptResult>('POST', '/invitations/accept', {
        body: { token: 'token-needs-mfa' },
      }),
    ).rejects.toMatchObject({ code: 'MFA_REQUIRED' })

    // MFA verify step
    await request('POST', '/auth/mfa/verify', { body: { code: '123456' } })

    // Second attempt succeeds
    const secondResult = await request<InvitationAcceptResult>('POST', '/invitations/accept', {
      body: { token: 'token-needs-mfa' },
    })
    expect(secondResult.email).toBe('mfa@example.test')
  })

  it('sends password reset request and receives generic response', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-4' }))
      .mockResolvedValueOnce(
        json(200, {
          message: 'If an active account exists with that email, a password reset link has been sent.',
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    const result = await request<PasswordResetResponse>('POST', '/auth/password-reset', {
      body: { email: 'anyuser@example.test' },
    })

    expect(result.message).toContain('If an active account exists')
    const postCall = fetchMock.mock.calls[1]
    expect(postCall[0]).toBe('/api/v1/auth/password-reset')
    expect(JSON.parse(postCall[1].body)).toEqual({ email: 'anyuser@example.test' })
  })

  it('confirms password reset with token and new password', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-5' }))
      .mockResolvedValueOnce(
        json(200, {
          message: 'Password has been reset successfully. Please log in with your new password.',
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    const result = await request<PasswordResetResponse>('POST', '/auth/password-reset/confirm', {
      body: { token: 'reset-token-xyz', password: 'Brand-New-Password-999!' },
    })

    expect(result.message).toContain('Password has been reset successfully')
    const postCall = fetchMock.mock.calls[1]
    expect(postCall[0]).toBe('/api/v1/auth/password-reset/confirm')
    expect(JSON.parse(postCall[1].body)).toEqual({
      token: 'reset-token-xyz',
      password: 'Brand-New-Password-999!',
    })
  })

  it('properly reports expired token errors for reset confirm', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { csrf_token: 'csrf-6' }))
      .mockResolvedValueOnce(
        json(400, {
          error: {
            code: 'INVALID',
            message: 'This password reset token has expired.',
            request_id: 'req-exp',
            retryable: false,
            details: { fields: { token: ['This password reset token has expired.'] } },
          },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      request<PasswordResetResponse>('POST', '/auth/password-reset/confirm', {
        body: { token: 'expired-token', password: 'Brand-New-Password-999!' },
      }),
    ).rejects.toMatchObject({
      status: 400,
      message: 'This password reset token has expired.',
    })
  })
})
