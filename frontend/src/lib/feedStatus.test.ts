import { describe, expect, it } from 'vitest'
import type { FeedStatus } from '../api/types'
import { describeFeed } from './feedStatus'

const NOW = new Date('2026-10-25T12:00:00Z')

const status = (overrides: Partial<FeedStatus> = {}, retrieval: Partial<FeedStatus['retrieval']> = {}): FeedStatus => ({
  source: 'cpsc',
  retrieval: {
    state: 'fresh',
    last_success_at: '2026-10-25T09:00:00Z',
    age_seconds: 10800,
    warning_after_hours: 10,
    stale_after_hours: 12,
    watermark: '2026-10-25',
    ...retrieval,
  },
  automated_proposals: { implemented: false, permitted: false, feed_fresh_enough: true, note: '' },
  last_attempt: null,
  last_success: null,
  last_failure: null,
  last_reconciliation: null,
  active_job: null,
  coverage: {
    ranges: [{ first_day: '2026-09-25', last_day: '2026-10-25' }],
    days_covered: 31,
    history_complete: false,
    note: '',
  },
  latest_upstream_publish_date: '2026-10-24',
  screening: {
    last_screened_at: '2026-10-20T12:00:00Z',
    last_inventory_screening_at: '2026-10-20T12:00:00Z',
    last_publication_rescreen_at: null,
    pending_publications: 2,
    inventory_screening_pending: false,
    behind_feed: true,
  },
  checked_at: NOW.toISOString(),
  ...overrides,
})

describe('feed banner', () => {
  it('keeps recent retrieval, screening age and historical coverage as separate lines', () => {
    const banner = describeFeed(status(), NOW)
    expect(banner.tone).toBe('ok')
    expect(banner.lines.map((l) => l.label)).toEqual(['Recent retrieval', 'Screening', 'Historical coverage'])
    expect(banner.lines[0].text).toBe('Last verified 3 h ago, through 2026-10-25.')
    expect(banner.lines[1].text).toBe(
      'Stock last fully screened 5 days ago; re-screening for 2 updated notices is not finished.',
    )
    expect(banner.lines[2].text).toContain('31 publish days fetched (2026-09-25 to 2026-10-25)')
    expect(banner.lines[2].text).toContain('Earlier history is unknown, not clear.')
  })

  it('warns, then marks the feed stale without claiming any automation is paused', () => {
    expect(describeFeed(status({}, { state: 'warning' }), NOW).tone).toBe('warning')
    const stale = describeFeed(status({}, { state: 'stale' }), NOW)
    expect(stale.tone).toBe('stale')
    expect(stale.headline).toBe('Recall feed stale: treat matches as incomplete and check the official notice')
  })

  it('never shows an unretrieved feed or missing coverage as clear', () => {
    const banner = describeFeed(
      status(
        {
          coverage: { ranges: [], days_covered: 0, history_complete: false, note: '' },
          screening: {
            last_screened_at: null,
            last_inventory_screening_at: null,
            last_publication_rescreen_at: null,
            pending_publications: 0,
            inventory_screening_pending: false,
            behind_feed: false,
          },
        },
        { state: 'never', last_success_at: null, watermark: null },
      ),
      NOW,
    )
    expect(banner.tone).toBe('stale')
    expect(banner.lines[0].text).toBe('No verified retrieval yet.')
    expect(banner.lines[1].text).toBe('No completed screening for this workspace yet.')
    expect(banner.lines[2].text).toContain('unknown, not clear')
  })

  it('reports a failed last attempt without changing the last verified retrieval', () => {
    const failed = {
      id: 'r2',
      kind: 'incremental' as const,
      status: 'failed' as const,
      first_day: '2026-10-23',
      last_day: '2026-10-25',
      started_at: '2026-10-25T11:00:00Z',
      finished_at: '2026-10-25T11:00:05Z',
      error_code: 'html_body',
      failed_window: '2026-10-24',
      windows_fetched: 1,
      windows_planned: 3,
    }
    const banner = describeFeed(status({ last_attempt: failed, last_failure: failed }), NOW)
    expect(banner.lines[0].text).toBe('Last verified 3 h ago, through 2026-10-25. The last attempt failed (html_body).')
    expect(banner.tone).toBe('ok')
  })
})
