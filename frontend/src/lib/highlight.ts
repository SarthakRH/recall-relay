export type Segment = { text: string; marked: boolean }

/** Split text into plain and marked segments. Overlapping or out-of-range spans are clipped, never invented. */
export function segmentText(text: string, spans: [number, number][]): Segment[] {
  const valid = spans
    .map(([start, end]) => [Math.max(0, start), Math.min(text.length, end)] as [number, number])
    .filter(([start, end]) => end > start)
    .sort((a, b) => a[0] - b[0])

  const segments: Segment[] = []
  let cursor = 0
  for (const [start, end] of valid) {
    if (end <= cursor) continue
    const from = Math.max(start, cursor)
    if (from > cursor) segments.push({ text: text.slice(cursor, from), marked: false })
    segments.push({ text: text.slice(from, end), marked: true })
    cursor = end
  }
  if (cursor < text.length) segments.push({ text: text.slice(cursor), marked: false })
  return segments
}
