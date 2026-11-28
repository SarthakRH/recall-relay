// Read-only case assistant prototype (ADR-0003, proposed): pure helpers for the panel.
// Model text is only ever rendered as React text nodes; nothing here builds HTML.

import { ApiError } from '../api/client'
import type { AssistantExplanation, CaseDetail } from '../api/types'

export const PROTOTYPE_LABEL = 'Prototype — read-only; cannot take actions.'

export const ASSESSMENT_LABELS: Record<string, string> = {
  possible_match: 'Possible match',
  identifier_conflict: 'Identifier conflict',
  insufficient_evidence: 'Insufficient evidence (not a clearance)',
}

export const MISSING_FIELD_LABELS: Record<string, string> = {
  brand: 'Brand',
  model: 'Model number',
  serial: 'Serial number',
  date_code: 'Date code',
  upc: 'UPC',
  label_photo: 'Label photo',
}

export type CitationTarget = { anchor: string; label: string }

/** Map a server source ID to the on-page element that shows that stored source. */
export function citationTarget(sourceId: string, detail: CaseDetail): CitationTarget | null {
  const [kind, id] = sourceId.split(':')
  if (kind === 'evidence') {
    const index = detail.evidence.findIndex((e) => e.id === id)
    return index < 0 ? null : { anchor: `evidence-${id}`, label: `Evidence ${index + 1}` }
  }
  if (kind === 'identifier') {
    const identifier = detail.notice.identifiers.find((i) => i.id === id)
    return identifier ? { anchor: `identifier-${id}`, label: `Notice identifier ${identifier.value}` } : null
  }
  if (kind === 'notice') return { anchor: 'notice-heading', label: sourceId.endsWith(':title') ? 'Notice title' : 'Notice description' }
  if (kind === 'stock') return { anchor: 'stock-heading', label: 'Stock record' }
  if (kind === 'comparison') return { anchor: 'comparison-heading', label: 'Identifier comparison' }
  return null
}

export type EvidenceAccount = { sent: number; cited: number; uncited: number; omitted: number; text: string }

export function evidenceAccount(result: AssistantExplanation): EvidenceAccount {
  const sent = result.evidence.sent.length
  const uncited = result.evidence.uncited.length
  const omitted = result.omitted_evidence
  const cited = sent - uncited
  const parts = [`${sent} evidence ${sent === 1 ? 'item' : 'items'} sent to the model`, `${cited} cited`, `${uncited} uncited`, `${omitted} omitted (not sent)`]
  return { sent, cited, uncited, omitted, text: parts.join(' · ') }
}

export function costText(result: AssistantExplanation): string {
  return result.cost_usd === null
    ? 'Cost not reported; it stays reserved against the spending cap until reconciled.'
    : `Provider-reported cost: $${result.cost_usd}.`
}

export type AssistantProblem = { title: string; detail: string; mayHaveBeenCharged: boolean }

/** Explain a failed request. Nothing here retries: asking again is always an explicit button press. */
export function assistantProblem(error: unknown): AssistantProblem {
  if (!(error instanceof ApiError)) {
    return { title: 'The assistant request failed', detail: String(error), mayHaveBeenCharged: true }
  }
  if (error.isNetwork) {
    return {
      title: 'No response from the server',
      detail: 'The question may have reached the model and been charged. It was not retried. Ask again only if you accept a second charge.',
      mayHaveBeenCharged: true,
    }
  }
  switch (error.code) {
    case 'AI_DISABLED':
      return { title: 'The assistant is turned off', detail: 'Continue the review manually with the evidence below.', mayHaveBeenCharged: false }
    case 'AI_DEMO_ONLY':
      return { title: 'Demo workspaces only', detail: 'The prototype runs only on synthetic demo data.', mayHaveBeenCharged: false }
    case 'AI_BUDGET_EXCEEDED':
      return { title: 'Spending cap reached', detail: 'No request was sent. Continue the review manually.', mayHaveBeenCharged: false }
    case 'AI_TIMEOUT_AFTER_DISPATCH':
      return {
        title: 'The model did not answer in time',
        detail: 'The request was sent and may be charged; its cost stays reserved until reconciled. It was not retried.',
        mayHaveBeenCharged: true,
      }
    case 'AI_CONTEXT_TOO_LARGE':
      return { title: 'This case is too large for the prototype', detail: 'No request was sent.', mayHaveBeenCharged: false }
  }
  if (error.status === 401) return { title: 'Your session ended', detail: 'Sign in again.', mayHaveBeenCharged: false }
  if (error.status === 403) {
    const csrf = /csrf/i.test(error.message)
    return {
      title: csrf ? 'The page security token expired' : 'Not allowed in this workspace',
      detail: csrf ? 'Nothing was sent to the model. A fresh token will be used if you ask again.' : error.message,
      mayHaveBeenCharged: false,
    }
  }
  if (error.status === 404) {
    return { title: 'Case not available', detail: 'It does not exist or belongs to another workspace.', mayHaveBeenCharged: false }
  }
  if (error.status === 400) return { title: 'Check the question', detail: error.message, mayHaveBeenCharged: false }
  const upstream = error.code.startsWith('AI_')
  return {
    title: upstream ? 'The model service failed' : 'The assistant request failed',
    detail: `${error.message} It was not retried.`,
    mayHaveBeenCharged: error.status >= 500,
  }
}
