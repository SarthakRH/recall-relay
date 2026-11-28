// T06: an import commit is a durable job. The page polls the import until the job finishes.
import type { ImportPreview } from '../api/types'

export type CommitPhase = 'idle' | 'queued' | 'running' | 'committed' | 'failed'

export function commitPhase(preview: ImportPreview | null): CommitPhase {
  if (!preview) return 'idle'
  if (preview.status === 'committed') return 'committed'
  const job = preview.commit_job
  if (!job) return 'idle'
  if (job.status === 'dead' || job.status === 'cancelled') return 'failed'
  if (job.status === 'leased') return 'running'
  if (job.status === 'succeeded') return 'running' // Succeeded but the import row not yet re-read.
  return 'queued'
}

export function isPolling(phase: CommitPhase): boolean {
  return phase === 'queued' || phase === 'running'
}

/** 1 s, 1.5 s, 2.25 s … capped at 5 s. Polling is a GET; the commit POST is never resent. */
export function nextPollDelay(polls: number): number {
  return Math.min(5000, Math.round(1000 * 1.5 ** Math.max(0, polls)))
}

/** Ignore a GET that settles after its import was replaced or its polling effect was cleaned up. */
export async function pollImportOnce<T>(
  load: () => Promise<T>,
  isCurrent: () => boolean,
  onSuccess: (value: T) => void,
  onFailure: (error: unknown) => void,
): Promise<void> {
  let value: T
  try {
    value = await load()
  } catch (error) {
    if (isCurrent()) onFailure(error)
    return
  }
  if (isCurrent()) onSuccess(value)
}

export function clearRecoveredPollError<T extends { source?: string }>(error: T | null): T | null {
  return error?.source === 'poll' ? null : error
}

export function commitStatusText(preview: ImportPreview | null): string {
  const phase = commitPhase(preview)
  const job = preview?.commit_job
  switch (phase) {
    case 'queued':
      return job && job.attempts > 0
        ? `Commit waiting to retry (attempt ${job.attempts} of ${job.max_attempts} failed: ${job.last_error_code || 'unknown'}).`
        : 'Commit queued. The stock changes when the worker applies it.'
    case 'running':
      return `Committing (attempt ${job?.attempts ?? 1} of ${job?.max_attempts ?? 3})…`
    case 'committed':
      return 'Import committed.'
    case 'failed':
      return `Commit stopped (${job?.last_error_code || job?.status}). No stock was changed by this job. An operator can retry it.`
    default:
      return ''
  }
}
