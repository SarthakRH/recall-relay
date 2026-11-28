import { describe, expect, it } from 'vitest'
import { segmentText } from './highlight'
import { KINDS, presentKind } from './kinds'
import { matchCase } from './router'

describe('segmentText', () => {
  it('marks exactly the given spans', () => {
    expect(segmentText('Models H7130 and H7131.', [[7, 12], [17, 22]])).toEqual([
      { text: 'Models ', marked: false },
      { text: 'H7130', marked: true },
      { text: ' and ', marked: false },
      { text: 'H7131', marked: true },
      { text: '.', marked: false },
    ])
  })

  it('clips overlapping and out-of-range spans without inventing text', () => {
    const segments = segmentText('abcdef', [[4, 99], [1, 3], [2, 5], [-4, 0]])
    expect(segments.map((s) => s.text).join('')).toBe('abcdef')
    expect(segments.filter((s) => s.marked).map((s) => s.text)).toEqual(['bc', 'de', 'f'])
  })
})

describe('candidate presentation', () => {
  it('never uses reassuring wording', () => {
    for (const kind of Object.values(KINDS)) {
      expect(`${kind.label} ${kind.explanation}`.toLowerCase()).not.toMatch(/\bsafe\b|recall-free|cleared\b/)
    }
  })

  it('keeps exact, ambiguous, conflicting and unknown visually and textually distinct', () => {
    const labels = new Set(Object.values(KINDS).map((k) => k.label))
    expect(labels.size).toBe(5)
    expect(new Set(['exact', 'ambiguous', 'conflicting', 'missing_identifiers'].map((k) => presentKind(k).tone)).size).toBe(4)
  })

  it('treats an unrecognized kind as unknown', () => {
    expect(presentKind('something-new').tone).toBe('unknown')
  })
})

describe('matchCase', () => {
  it('extracts a case id from the path', () => {
    expect(matchCase('/cases/abc-123')).toBe('abc-123')
    expect(matchCase('/cases')).toBeNull()
    expect(matchCase('/cases/a/b')).toBeNull()
  })
})
