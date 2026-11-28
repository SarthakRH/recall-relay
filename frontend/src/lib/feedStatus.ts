import type { FeedStatus } from '../api/types'

export type FeedLine = { label: string; text: string }
export type FeedBanner = { tone: 'ok' | 'warning' | 'stale'; headline: string; lines: FeedLine[] }

function age(seconds: number): string {
  const hours = Math.floor(seconds / 3600)
  if (hours >= 48) return `${Math.floor(hours / 24)} days`
  if (hours >= 1) return `${hours} h`
  return `${Math.max(1, Math.floor(seconds / 60))} min`
}

function since(iso: string, now: Date): string {
  return age(Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000))
}

/** Three separate answers: recent retrieval, this workspace's screening, and historical coverage. */
export function describeFeed(status: FeedStatus, now: Date = new Date()): FeedBanner {
  const r = status.retrieval
  const failure =
    status.last_attempt?.status === 'failed' ? ` The last attempt failed (${status.last_attempt.error_code}).` : ''
  let retrieval: string
  if (r.state === 'never' || !r.last_success_at) {
    retrieval = 'No verified retrieval yet.'
  } else {
    retrieval = `Last verified ${since(r.last_success_at, now)} ago, through ${r.watermark}.`
  }
  const s = status.screening
  const pending: string[] = []
  if (s.pending_publications > 0) {
    pending.push(
      `re-screening for ${s.pending_publications} updated notice${s.pending_publications === 1 ? '' : 's'} is not finished`,
    )
  }
  if (s.inventory_screening_pending) pending.push('a stock screening job is still running')
  const screening =
    (s.last_screened_at
      ? `Stock last fully screened ${since(s.last_screened_at, now)} ago`
      : 'No completed screening for this workspace yet') +
    (pending.length ? `; ${pending.join('; ')}.` : s.behind_feed ? '; screening is behind the feed.' : '.')
  const ranges = status.coverage.ranges
  const coverage = ranges.length
    ? `${status.coverage.days_covered} publish days fetched (${ranges[0].first_day} to ${ranges[ranges.length - 1].last_day}` +
      `${ranges.length > 1 ? `, ${ranges.length} separate ranges` : ''}). Earlier history is unknown, not clear.`
    : 'No historical coverage recorded. Missing history is unknown, not clear.'
  const lines = [
    { label: 'Recent retrieval', text: retrieval + failure },
    { label: 'Screening', text: screening },
    { label: 'Historical coverage', text: coverage },
  ]
  if (r.state === 'fresh') return { tone: 'ok', headline: 'Recall feed current', lines }
  if (r.state === 'warning') {
    return { tone: 'warning', headline: `Recall feed ageing: stale after ${r.stale_after_hours} hours`, lines }
  }
  return {
    tone: 'stale',
    headline:
      r.state === 'never'
        ? 'Recall feed not yet retrieved: treat matches as incomplete'
        : 'Recall feed stale: treat matches as incomplete and check the official notice',
    lines,
  }
}
