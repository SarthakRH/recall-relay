// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { resetCsrf } from '../api/client'
import type { MembershipSummary, NotificationItem, NotificationList, UnreadCountResponse } from '../api/types'
import { NotificationIndicator } from '../components/NotificationIndicator'
import { NotificationInboxModal } from '../components/NotificationInbox'

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

const mockWorkspace: MembershipSummary = {
  tenant_id: 'ten-1',
  tenant_name: 'Acme Test Corp',
  tenant_slug: 'acme-corp',
  tenant_mode: 'live',
  roles: ['operator'],
}

const mockNotifAssigned: NotificationItem = {
  id: 'notif-assigned-1',
  action: 'task_assigned',
  action_label: 'Evidence requested',
  actor_email: 'lead@example.test',
  case_id: 'case-uuid-1',
  case_display: 'CASE-2026-001',
  case_status: 'OPEN',
  item_sku: 'SKU-001',
  item_model: 'MODEL-A',
  task_id: 'task-uuid-1',
  task_status: 'open',
  is_task_outstanding: true,
  read_at: null,
  is_read: false,
  created_at: '2026-10-25T12:00:00.000Z',
}

const mockNotifAnswered: NotificationItem = {
  id: 'notif-answered-2',
  action: 'task_answered',
  action_label: 'Evidence provided',
  actor_email: 'field@example.test',
  case_id: 'case-uuid-2',
  case_display: 'CASE-2026-002',
  case_status: 'MATCHED',
  item_sku: 'SKU-002',
  item_model: 'MODEL-B',
  task_id: 'task-uuid-2',
  task_status: 'answered',
  is_task_outstanding: false,
  read_at: '2026-10-25T12:30:00.000Z',
  is_read: true,
  created_at: '2026-10-25T12:15:00.000Z',
}

beforeEach(() => {
  resetCsrf()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  resetCsrf()
})

describe('NotificationIndicator', () => {
  it('renders unread badge and accessible label when unread count > 0', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('/notifications/unread-count')) {
        const res: UnreadCountResponse = { unread_count: 3 }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<NotificationIndicator workspace={mockWorkspace} />)

    const button = await screen.findByRole('button', { name: /notifications \(3 unread\)/i })
    expect(button).toBeDefined()

    const badge = screen.getByTestId('unread-count-badge')
    expect(badge.textContent).toBe('3')
  })

  it('renders without badge when unread count is 0', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('/notifications/unread-count')) {
        const res: UnreadCountResponse = { unread_count: 0 }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<NotificationIndicator workspace={mockWorkspace} />)

    const button = await screen.findByRole('button', { name: /notifications \(no unread\)/i })
    expect(button).toBeDefined()
    expect(screen.queryByTestId('unread-count-badge')).toBeNull()
  })
})

describe('NotificationInboxModal', () => {
  it('displays notifications, distinguishes unread notification from outstanding task, and opens case', async () => {
    const onUnreadCountChange = vi.fn()

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        const res: NotificationList = {
          results: [mockNotifAssigned, mockNotifAnswered],
          next_cursor: null,
          has_more: false,
          unread_count: 1,
        }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={onUnreadCountChange}
      />,
    )

    // Modal renders
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toBeDefined()
    expect(screen.getByText('Notifications')).toBeDefined()
    expect(screen.getByText('Acme Test Corp ·')).toBeDefined()

    // Verifies notification 1 (Assigned, unread, task outstanding)
    expect(screen.getByText('Evidence requested')).toBeDefined()
    expect(screen.getByText('CASE-2026-001')).toBeDefined()
    expect(screen.getByText('Unread')).toBeDefined()
    expect(screen.getByText('Outstanding Task')).toBeDefined()
    expect(screen.getByRole('button', { name: 'Respond to Task →' })).toBeDefined()
    expect(screen.getByRole('button', { name: 'Mark read' })).toBeDefined()

    // Verifies notification 2 (Answered, read, task answered)
    expect(screen.getByText('Evidence provided')).toBeDefined()
    expect(screen.getByText('CASE-2026-002')).toBeDefined()
    expect(screen.getByText('Read')).toBeDefined()
    expect(screen.getByText('Task Answered')).toBeDefined()
    expect(screen.getByRole('button', { name: 'View Case →' })).toBeDefined()

    // Unread count callback was called
    expect(onUnreadCountChange).toHaveBeenCalledWith(1)
  })

  it('marks single notification as read', async () => {
    const onUnreadCountChange = vi.fn()

    const updatedItem: NotificationItem = {
      ...mockNotifAssigned,
      is_read: true,
      read_at: '2026-10-25T13:00:00Z',
    }

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes(`/notifications/${mockNotifAssigned.id}/read`)) {
        return Promise.resolve(json(200, updatedItem))
      }
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        const res: NotificationList = {
          results: [mockNotifAssigned],
          next_cursor: null,
          has_more: false,
          unread_count: 1,
        }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={onUnreadCountChange}
      />,
    )

    const markReadBtn = await screen.findByRole('button', { name: 'Mark read' })
    fireEvent.click(markReadBtn)

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Mark read' })).toBeNull()
    })

    // Now item should show Read badge while task is still open (outstanding task)
    expect(screen.getByText('Read')).toBeDefined()
    expect(screen.getByText('Outstanding Task')).toBeDefined()
    expect(onUnreadCountChange).toHaveBeenCalledWith(0)
  })

  it('marks all notifications as read', async () => {
    const onUnreadCountChange = vi.fn()

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('/notifications/mark-all-read')) {
        return Promise.resolve(json(200, { marked_read: 1, unread_count: 0 }))
      }
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        const res: NotificationList = {
          results: [mockNotifAssigned],
          next_cursor: null,
          has_more: false,
          unread_count: 1,
        }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={onUnreadCountChange}
      />,
    )

    const markAllBtn = (await screen.findByRole('button', { name: 'Mark all read' })) as HTMLButtonElement
    expect(markAllBtn.disabled).toBe(false)

    fireEvent.click(markAllBtn)

    await waitFor(() => {
      expect((screen.getByRole('button', { name: 'Mark all read' }) as HTMLButtonElement).disabled).toBe(true)
    })

    expect(screen.getByText('Read')).toBeDefined()
    expect(screen.queryByText('Unread')).toBeNull()
    expect(onUnreadCountChange).toHaveBeenCalledWith(0)
  })

  it('filters by unread only and displays empty state when none exist', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('unread_only=true')) {
        const res: NotificationList = {
          results: [],
          next_cursor: null,
          has_more: false,
          unread_count: 0,
        }
        return Promise.resolve(json(200, res))
      }
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        const res: NotificationList = {
          results: [mockNotifAnswered], // only read notification
          next_cursor: null,
          has_more: false,
          unread_count: 0,
        }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={vi.fn()}
      />,
    )

    expect(await screen.findByText('Evidence provided')).toBeDefined()

    const unreadTab = screen.getByRole('button', { name: /unread only/i })
    fireEvent.click(unreadTab)

    expect(await screen.findByText('No unread notifications')).toBeDefined()
    expect(screen.getByText(/all caught up!/i)).toBeDefined()
  })

  it('displays error recovery panel on membership revocation (403)', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        return Promise.resolve(
          json(403, {
            error: {
              code: 'no_active_membership',
              message: 'Your membership in this workspace has been revoked.',
            },
          }),
        )
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={vi.fn()}
      />,
    )

    expect(await screen.findByText(/your membership in this workspace has been revoked/i)).toBeDefined()
  })

  it('supports cursor pagination loading older notifications', async () => {
    const olderItem: NotificationItem = {
      ...mockNotifAnswered,
      id: 'notif-older-3',
      case_display: 'CASE-2026-OLD',
    }

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/auth/csrf')) {
        return Promise.resolve(json(200, { csrf_token: 'csrf-1' }))
      }
      if (url.includes('cursor=cursor-123')) {
        const res: NotificationList = {
          results: [olderItem],
          next_cursor: null,
          has_more: false,
          unread_count: 0,
        }
        return Promise.resolve(json(200, res))
      }
      if (url.includes('/notifications?') || url.endsWith('/notifications')) {
        const res: NotificationList = {
          results: [mockNotifAssigned],
          next_cursor: 'cursor-123',
          has_more: true,
          unread_count: 1,
        }
        return Promise.resolve(json(200, res))
      }
      return Promise.resolve(json(404, { error: { code: 'not_found' } }))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <NotificationInboxModal
        workspace={mockWorkspace}
        isOpen={true}
        onClose={vi.fn()}
        onUnreadCountChange={vi.fn()}
      />,
    )

    expect(await screen.findByText('CASE-2026-001')).toBeDefined()

    const loadMoreBtn = screen.getByRole('button', { name: 'Load older notifications' })
    fireEvent.click(loadMoreBtn)

    expect(await screen.findByText('CASE-2026-OLD')).toBeDefined()
    expect(screen.getByText('CASE-2026-001')).toBeDefined()
    expect(screen.queryByRole('button', { name: 'Load older notifications' })).toBeNull()
  })
})
