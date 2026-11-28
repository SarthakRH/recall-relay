import { describe, expect, it } from 'vitest'
import type { NoticeProvenance } from '../api/types'
import { provenanceLines } from './provenance'

const when = (iso: string) => new Date(iso).toLocaleString()

const feed = (publication: NoticeProvenance['publication']): NoticeProvenance => ({
  kind: 'feed_response',
  revision_retrieved_at: '2026-10-25T01:00:00+00:00',
  feed_response: {
    response_id: 'r1',
    run_id: 'run1',
    window_start: '2024-11-05',
    window_end: '2024-11-05',
    request_url: 'https://www.saferproducts.gov/RestWebServices/Recall?format=json',
    http_status: 200,
    retrieved_at: '2026-10-25T01:00:00+00:00',
    payload_sha256: 'a'.repeat(64),
  },
  publication,
  note: 'Read from a stored CPSC feed response for the publish-date window 2024-11-05, retrieved 2026-10-25T01:00:00+00:00. Feed coverage is limited to the windows fetched; it is not complete history and does not guarantee live monitoring.',
})

describe('notice provenance lines', () => {
  it('labels a saved fixture as a saved fixture', () => {
    const lines = provenanceLines({
      kind: 'saved_fixture',
      revision_retrieved_at: '2026-09-27T00:00:00+00:00',
      feed_response: null,
      publication: null,
      note: 'Saved fixture (cpsc-recall-25036.json), loaded from a stored file; not live monitoring. Coverage may be incomplete.',
    })
    expect(lines[0]).toContain('Saved fixture')
    expect(lines[2]).toBe('The publication this case was screened under is not recorded.')
  })

  it('keeps an old revision retrieval separate from a newer reused-content publication', () => {
    const lines = provenanceLines(
      feed({
        id: 'p3',
        generation: 3,
        observed_at: '2026-10-25T04:00:00+00:00',
        is_current: true,
        latest_observed_at: '2026-10-25T06:00:00+00:00',
      }),
    )
    expect(lines[0]).not.toContain('Saved fixture')
    expect(lines[0]).toContain('not complete history')
    expect(lines[1]).toBe(`This revision was first retrieved ${when('2026-10-25T01:00:00+00:00')}.`)
    expect(lines[2]).toBe(
      `Screened under publication 3, observed ${when('2026-10-25T04:00:00+00:00')}; last seen unchanged ${when('2026-10-25T06:00:00+00:00')}.`,
    )
  })

  it('shows an older screened publication with only its own time', () => {
    const lines = provenanceLines(
      feed({ id: 'p2', generation: 2, observed_at: '2026-10-25T02:00:00+00:00', is_current: false, latest_observed_at: null }),
    )
    expect(lines[2]).toBe(
      `Screened under publication 2, observed ${when('2026-10-25T02:00:00+00:00')} (a newer publication exists).`,
    )
  })
})
