import { useEffect, useState } from 'react'
import { request } from '../api/client'
import type { MembershipSummary, UnreadCountResponse } from '../api/types'
import { NotificationInboxModal } from './NotificationInbox'

type Props = {
  workspace: MembershipSummary
}

export function NotificationIndicator({ workspace }: Props) {
  const [unreadCount, setUnreadCount] = useState<number>(0)
  const [isInboxOpen, setIsInboxOpen] = useState(false)

  useEffect(() => {
    let active = true
    async function fetchUnread() {
      try {
        const res = await request<UnreadCountResponse>('GET', '/notifications/unread-count')
        if (active) {
          setUnreadCount(res.unread_count)
        }
      } catch {
        // Non-blocking indicator fetch; will retry on tenant switch or inbox open
      }
    }
    fetchUnread()
    return () => {
      active = false
    }
  }, [workspace.tenant_id])

  return (
    <>
      <button
        type="button"
        className="button link notification-trigger"
        aria-label={
          unreadCount > 0
            ? `Notifications (${unreadCount} unread)`
            : 'Notifications (no unread)'
        }
        aria-haspopup="dialog"
        aria-expanded={isInboxOpen}
        onClick={() => setIsInboxOpen(true)}
        style={{
          position: 'relative',
          display: 'inline-flex',
          alignItems: 'center',
          gap: '0.35rem',
        }}
      >
        <span>Inbox</span>
        {unreadCount > 0 ? (
          <span
            className="badge badge-unread"
            data-testid="unread-count-badge"
            aria-hidden="true"
            style={{
              display: 'inline-block',
              padding: '0.1rem 0.4rem',
              fontSize: '0.75rem',
              fontWeight: 700,
              lineHeight: 1,
              borderRadius: '9999px',
              backgroundColor: 'var(--accent, #e53e3e)',
              color: '#ffffff',
            }}
          >
            {unreadCount}
          </span>
        ) : null}
      </button>

      <NotificationInboxModal
        workspace={workspace}
        isOpen={isInboxOpen}
        onClose={() => setIsInboxOpen(false)}
        onUnreadCountChange={setUnreadCount}
      />
    </>
  )
}
