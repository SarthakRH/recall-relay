import { describe, expect, it } from 'vitest'
import type { ImportPreview, Job } from '../api/types'
import {
  clearRecoveredPollError,
  commitPhase,
  commitStatusText,
  isPolling,
  nextPollDelay,
  pollImportOnce,
} from './importJob'

const job = (overrides: Partial<Job> = {}): Job => ({
  id: 'j1',
  kind: 'inventory.commit_import',
  status: 'queued',
  attempts: 0,
  max_attempts: 3,
  available_at: '2026-10-03T00:00:00Z',
  last_error_code: '',
  created_at: '2026-10-03T00:00:00Z',
  finished_at: null,
  ...overrides,
})

const preview = (status: ImportPreview['status'], commit_job: Job | null) =>
  ({ status, commit_job, screening_job: null }) as unknown as ImportPreview

describe('import commit job', () => {
  it('maps job states to phases and only polls while unfinished', () => {
    expect(commitPhase(null)).toBe('idle')
    expect(commitPhase(preview('previewed', null))).toBe('idle')
    expect(commitPhase(preview('previewed', job()))).toBe('queued')
    expect(commitPhase(preview('previewed', job({ status: 'leased', attempts: 1 })))).toBe('running')
    expect(commitPhase(preview('committed', job({ status: 'succeeded' })))).toBe('committed')
    expect(commitPhase(preview('previewed', job({ status: 'dead', last_error_code: 'import_conflict' })))).toBe('failed')
    expect(isPolling('queued') && isPolling('running')).toBe(true)
    expect(isPolling('committed') || isPolling('failed') || isPolling('idle')).toBe(false)
  })

  it('backs off polling to at most five seconds', () => {
    expect([0, 1, 2, 3, 10].map(nextPollDelay)).toEqual([1000, 1500, 2250, 3375, 5000])
  })

  it('explains retries and failures', () => {
    expect(commitStatusText(preview('previewed', job({ attempts: 1, last_error_code: 'OperationalError' })))).toMatch(
      /attempt 1 of 3 failed: OperationalError/,
    )
    expect(commitStatusText(preview('previewed', job({ status: 'dead', last_error_code: 'import_conflict' })))).toMatch(
      /stopped \(import_conflict\).*operator can retry/,
    )
  })

  it('ignores a delayed GET response or error after the import changes', async () => {
    let generation = 0
    let resolveOld!: (value: ImportPreview) => void
    let rejectOld!: (error: Error) => void
    const oldResponse = new Promise<ImportPreview>((resolve) => {
      resolveOld = resolve
    })
    const oldError = new Promise<ImportPreview>((_resolve, reject) => {
      rejectOld = reject
    })
    const applied: ImportPreview[] = []
    const failures: unknown[] = []
    const poll = (load: () => Promise<ImportPreview>) =>
      pollImportOnce(load, () => generation === 0, (value) => applied.push(value), (error) => failures.push(error))

    const responsePoll = poll(() => oldResponse)
    const errorPoll = poll(() => oldError)
    generation += 1 // Reset/select or stage another file invalidates the in-flight GETs.
    resolveOld(preview('committed', job({ status: 'succeeded' })))
    rejectOld(new Error('old import failed'))
    await Promise.all([responsePoll, errorPoll])
    expect(applied).toEqual([])
    expect(failures).toEqual([])
  })

  it('recovers from a failed GET with Retry and clears only its polling error', async () => {
    const state: {
      polls: number
      error: { source?: string; title: string } | null
      preview: ImportPreview | null
    } = { polls: 0, error: null, preview: null }
    const fetchOnce = (load: () => Promise<ImportPreview>) =>
      pollImportOnce(
        load,
        () => true,
        (value) => {
          state.preview = value
          state.polls += 1
          state.error = clearRecoveredPollError(state.error)
        },
        () => {
          state.error = { source: 'poll', title: 'Commit status could not be read' }
        },
      )

    await fetchOnce(async () => {
      throw new Error('temporary GET failure')
    })
    expect(state.error?.title).toBe('Commit status could not be read')
    await fetchOnce(async () => preview('committed', job({ status: 'succeeded' }))) // Retry uses GET.
    expect(state.polls).toBe(1)
    expect(state.preview?.status).toBe('committed')
    expect(state.error).toBeNull()

    state.error = { title: 'A separate upload error' }
    await fetchOnce(async () => preview('committed', job({ status: 'succeeded' })))
    expect(state.error).toEqual({ title: 'A separate upload error' })
  })
})
