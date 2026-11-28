import type { CandidateKind } from '../api/types'

export type KindPresentation = { label: string; symbol: string; tone: string; explanation: string }

// Wording never implies safety: every state still needs human review.
export const KINDS: Record<CandidateKind, KindPresentation> = {
  exact: {
    label: 'Listed model found',
    symbol: '●',
    tone: 'exact',
    explanation: 'Every recorded model is listed in the notice and the brand is named. Confirm the physical label.',
  },
  ambiguous: {
    label: 'Needs a closer check',
    symbol: '◐',
    tone: 'ambiguous',
    explanation: 'Some details agree. Check the criteria in the notice and collect any missing details before deciding.',
  },
  conflicting: {
    label: 'Records disagree',
    symbol: '▲',
    tone: 'conflict',
    explanation: 'One identifier matches the notice and another disagrees. Check which record is right.',
  },
  missing_identifiers: {
    label: 'Model missing',
    symbol: '?',
    tone: 'unknown',
    explanation: 'The brand is named, but no model is recorded. Status stays unknown until evidence arrives.',
  },
  unlisted_model: {
    label: 'Review unlisted model',
    symbol: '?',
    tone: 'unknown',
    explanation: 'The brand is named but the model was not found among extracted identifiers. This is not a clearance.',
  },
}

export function presentKind(kind: string): KindPresentation {
  return (
    KINDS[kind as CandidateKind] ?? {
      label: 'Unrecognized state',
      symbol: '?',
      tone: 'unknown',
      explanation: 'Treat as unknown and review.',
    }
  )
}

export const FIELD_LABELS: Record<string, string> = {
  brand: 'Brand',
  model: 'Model (label)',
  alternate_model: 'Model (alternate record)',
  upc: 'UPC',
  sku: 'SKU',
  serial: 'Serial',
  date_code: 'Date code',
  lot_code: 'Lot code',
}
