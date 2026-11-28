import { useEffect, useState } from 'react'
import { request } from '../api/client'
import type { FeedStatus } from '../api/types'
import { describeFeed } from '../lib/feedStatus'

const REFRESH_MS = 5 * 60 * 1000

/** Persistent feed banner (master guide §7.7): shown on every page while signed in. */
export function FeedStatusBanner({ tenantId }: { tenantId: string }) {
  const [status, setStatus] = useState<FeedStatus | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let live = true
    const load = () =>
      request<FeedStatus>('GET', '/feed-status').then(
        (data) => {
          if (live) {
            setStatus(data)
            setFailed(false)
          }
        },
        () => {
          if (live) setFailed(true)
        },
      )
    void load()
    const timer = window.setInterval(load, REFRESH_MS)
    return () => {
      live = false
      window.clearInterval(timer)
    }
  }, [tenantId])

  if (!status) {
    return failed ? (
      <div className="feed-banner feed-stale" role="status">
        <strong>Recall feed status unavailable.</strong> Treat matches as incomplete until it loads.
      </div>
    ) : null
  }
  const banner = describeFeed(status)
  return (
    <div className={`feed-banner feed-${banner.tone}`} role={banner.tone === 'ok' ? 'status' : 'alert'}>
      <div className="feed-lead">
        <span className="feed-dot" aria-hidden="true" />
        <strong>{banner.headline}</strong>
        {failed ? <span className="small">Last refresh failed</span> : null}
      </div>
      <details>
        <summary>Feed details</summary>
        <ul className="feed-lines">
          {banner.lines.map((line) => (
            <li key={line.label}>
              <span className="feed-label">{line.label}</span> {line.text}
            </li>
          ))}
        </ul>
      </details>
    </div>
  )
}
