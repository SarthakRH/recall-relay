import { useEffect, useState } from 'react'
import { request } from '../api/client'
import type { MembershipSummary, NotificationItem, NotificationList } from '../api/types'
import { ErrorRecoveryPanel, LoadingState } from './Feedback'
import { navigate } from '../lib/router'

type Props = {
  workspace: MembershipSummary
  isOpen: boolean
  onClose: () => void
  onUnreadCountChange: (count: number) => void
}

export function NotificationInboxModal({
  workspace,
  isOpen,
  onClose,
  onUnreadCountChange,
}: Props) {
  const [filter, setFilter] = useState<'all' | 'unread'>('all')
  const [notifications, setNotifications] = useState<NotificationItem[]>([])
  const [unreadCount, setUnreadCount] = useState<number>(0)
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [markingAll, setMarkingAll] = useState(false)

  useEffect(() => {
    if (!isOpen) return
    let active = true

    const params = new URLSearchParams()
    if (filter === 'unread') params.set('unread_only', 'true')
    params.set('limit', '20')

    request<NotificationList>('GET', `/notifications?${params.toString()}`)
      .then((res) => {
        if (!active) return
        setNotifications(res.results)
        setNextCursor(res.next_cursor)
        setHasMore(res.has_more)
        setUnreadCount(res.unread_count)
        onUnreadCountChange(res.unread_count)
      })
      .catch((caught) => {
        if (!active) return
        setError(caught)
      })
      .finally(() => {
        if (!active) return
        setLoading(false)
      })

    return () => {
      active = false
    }
  }, [isOpen, filter, workspace.tenant_id, onUnreadCountChange])

  function handleFilterChange(newFilter: 'all' | 'unread') {
    setFilter(newFilter)
    setLoading(true)
    setError(null)
  }

  function handleRetry() {
    setLoading(true)
    setError(null)
    const params = new URLSearchParams()
    if (filter === 'unread') params.set('unread_only', 'true')
    params.set('limit', '20')

    request<NotificationList>('GET', `/notifications?${params.toString()}`)
      .then((res) => {
        setNotifications(res.results)
        setNextCursor(res.next_cursor)
        setHasMore(res.has_more)
        setUnreadCount(res.unread_count)
        onUnreadCountChange(res.unread_count)
      })
      .catch((caught) => {
        setError(caught)
      })
      .finally(() => {
        setLoading(false)
      })
  }

  async function loadOlderNotifications() {
    if (!nextCursor || loadingMore) return
    setLoadingMore(true)
    try {
      const params = new URLSearchParams()
      if (filter === 'unread') params.set('unread_only', 'true')
      params.set('limit', '20')
      params.set('cursor', nextCursor)

      const res = await request<NotificationList>('GET', `/notifications?${params.toString()}`)
      setNotifications((prev) => [...prev, ...res.results])
      setNextCursor(res.next_cursor)
      setHasMore(res.has_more)
      setUnreadCount(res.unread_count)
      onUnreadCountChange(res.unread_count)
    } catch (caught) {
      setError(caught)
    } finally {
      setLoadingMore(false)
    }
  }

  async function handleMarkRead(id: string) {
    try {
      const updated = await request<NotificationItem>('POST', `/notifications/${id}/read`, {
        noAutoRetry: true,
      })
      setNotifications((prev) => prev.map((item) => (item.id === id ? updated : item)))
      setUnreadCount((c) => {
        const next = Math.max(0, c - 1)
        onUnreadCountChange(next)
        return next
      })
    } catch (caught) {
      setError(caught)
    }
  }

  async function handleMarkAllRead() {
    setMarkingAll(true)
    setError(null)
    try {
      await request<{ marked_read: number; unread_count: number }>(
        'POST',
        '/notifications/mark-all-read',
        { noAutoRetry: true },
      )
      setNotifications((prev) =>
        prev.map((item) => ({ ...item, is_read: true, read_at: new Date().toISOString() })),
      )
      setUnreadCount(0)
      onUnreadCountChange(0)
    } catch (caught) {
      setError(caught)
    } finally {
      setMarkingAll(false)
    }
  }

  function handleOpenCase(item: NotificationItem) {
    if (!item.is_read) {
      handleMarkRead(item.id)
    }
    onClose()
    navigate(`/cases/${item.case_id}`)
  }

  if (!isOpen) return null

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="inbox-title"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.5)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 100,
        padding: '1rem',
      }}
    >
      <div
        className="card modal-content"
        style={{
          width: '100%',
          maxWidth: '42rem',
          maxHeight: '90vh',
          display: 'flex',
          flexDirection: 'column',
          margin: 0,
          background: 'var(--surface)',
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'baseline',
            borderBottom: '1px solid var(--border)',
            paddingBottom: '0.75rem',
            marginBottom: '0.5rem',
          }}
        >
          <div>
            <h2 id="inbox-title" style={{ margin: 0 }}>
              Notifications
            </h2>
            <span className="muted small">
              {workspace.tenant_name} ·{' '}
              <strong style={{ color: unreadCount > 0 ? 'var(--accent)' : 'inherit' }}>
                {unreadCount} unread
              </strong>
            </span>
          </div>
          <button
            type="button"
            className="button secondary small"
            onClick={onClose}
            aria-label="Close notification inbox"
          >
            ✕ Close
          </button>
        </div>

        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '0.5rem',
            padding: '0.5rem 0',
          }}
        >
          <div style={{ display: 'inline-flex', gap: '0.25rem' }}>
            <button
              type="button"
              className={`button small ${filter === 'all' ? 'primary' : 'secondary'}`}
              onClick={() => handleFilterChange('all')}
              aria-pressed={filter === 'all'}
            >
              All
            </button>
            <button
              type="button"
              className={`button small ${filter === 'unread' ? 'primary' : 'secondary'}`}
              onClick={() => handleFilterChange('unread')}
              aria-pressed={filter === 'unread'}
            >
              Unread only ({unreadCount})
            </button>
          </div>

          <button
            type="button"
            className="button secondary small"
            disabled={unreadCount === 0 || markingAll}
            onClick={handleMarkAllRead}
          >
            {markingAll ? 'Marking…' : 'Mark all read'}
          </button>
        </div>

        {error ? (
          <div style={{ margin: '0.5rem 0' }}>
            <ErrorRecoveryPanel
              error={error}
              title="Notification error"
              onRetry={handleRetry}
            />
          </div>
        ) : null}

        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            paddingRight: '0.25rem',
            margin: '0.5rem 0',
          }}
        >
          {loading ? (
            <LoadingState label="Loading notifications…" />
          ) : notifications.length === 0 ? (
            <div className="state-empty" style={{ textAlign: 'center', padding: '2rem 1rem' }}>
              <p className="state-title">
                {filter === 'unread' ? 'No unread notifications' : 'No notifications'}
              </p>
              <p className="muted small">
                {filter === 'unread'
                  ? 'All caught up! New evidence requests and responses will appear here.'
                  : 'Notifications for evidence requests and task updates will be delivered here.'}
              </p>
            </div>
          ) : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: '0.6rem' }}>
              {notifications.map((item) => {
                const isAssigned = item.action === 'task_assigned'

                return (
                  <li
                    key={item.id}
                    className="card"
                    style={{
                      margin: 0,
                      padding: '0.75rem 1rem',
                      borderLeft: item.is_read
                        ? '4px solid var(--border)'
                        : '4px solid var(--accent)',
                      background: item.is_read ? 'var(--surface)' : 'var(--exact-bg)',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'flex-start',
                        flexWrap: 'wrap',
                        gap: '0.5rem',
                      }}
                    >
                      <div>
                        <strong>{item.action_label}</strong>
                        {item.actor_email ? (
                          <span className="muted small"> · by {item.actor_email}</span>
                        ) : null}
                      </div>
                      <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
                        {/* Notification Read Status */}
                        {item.is_read ? (
                          <span
                            className="small muted"
                            style={{
                              padding: '0.1rem 0.4rem',
                              borderRadius: '4px',
                              border: '1px solid var(--border)',
                            }}
                          >
                            Read
                          </span>
                        ) : (
                          <span
                            className="small"
                            style={{
                              padding: '0.1rem 0.4rem',
                              borderRadius: '4px',
                              background: 'var(--accent)',
                              color: 'var(--accent-text)',
                              fontWeight: 600,
                            }}
                          >
                            Unread
                          </span>
                        )}

                        {/* Distinct Outstanding Task State */}
                        {item.is_task_outstanding ? (
                          <span
                            className="small"
                            title="Task is still open and needs an answer"
                            style={{
                              padding: '0.1rem 0.4rem',
                              borderRadius: '4px',
                              background: 'var(--ambiguous-bg)',
                              color: 'var(--ambiguous-fg)',
                              fontWeight: 600,
                            }}
                          >
                            Outstanding Task
                          </span>
                        ) : item.task_status === 'answered' ? (
                          <span
                            className="small muted"
                            style={{
                              padding: '0.1rem 0.4rem',
                              borderRadius: '4px',
                              background: 'var(--demo-bg)',
                              color: 'var(--demo-fg)',
                            }}
                          >
                            Task Answered
                          </span>
                        ) : null}
                      </div>
                    </div>

                    <div style={{ margin: '0.25rem 0', fontSize: '0.95rem' }}>
                      <span>Case: </span>
                      <strong>{item.case_display}</strong>
                      <span className="muted small"> ({item.case_status})</span>
                    </div>

                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        flexWrap: 'wrap',
                        gap: '0.5rem',
                        marginTop: '0.25rem',
                      }}
                    >
                      <span className="muted small">
                        {new Date(item.created_at).toLocaleString()}
                      </span>

                      <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                        {!item.is_read ? (
                          <button
                            type="button"
                            className="button secondary small"
                            onClick={() => handleMarkRead(item.id)}
                          >
                            Mark read
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="button primary small"
                          onClick={() => handleOpenCase(item)}
                        >
                          {isAssigned && item.is_task_outstanding ? 'Respond to Task →' : 'View Case →'}
                        </button>
                      </div>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}

          {hasMore && !loading ? (
            <div style={{ textAlign: 'center', marginTop: '1rem' }}>
              <button
                type="button"
                className="button secondary small"
                disabled={loadingMore}
                onClick={loadOlderNotifications}
              >
                {loadingMore ? 'Loading older…' : 'Load older notifications'}
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}

export { NotificationInboxModal as NotificationInbox }
