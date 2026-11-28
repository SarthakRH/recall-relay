import type { NoticeProvenance } from '../api/types'

const when = (iso: string) => new Date(iso).toLocaleString()

/** Source lines for a case notice, built only from its own stored provenance. */
export function provenanceLines(p: NoticeProvenance): string[] {
  const lines = [p.note, `This revision was first retrieved ${when(p.revision_retrieved_at)}.`]
  if (p.publication) {
    const pub = p.publication
    let text = `Screened under publication ${pub.generation}, observed ${when(pub.observed_at)}`
    if (pub.is_current && pub.latest_observed_at && pub.latest_observed_at !== pub.observed_at) {
      text += `; last seen unchanged ${when(pub.latest_observed_at)}`
    }
    lines.push(`${text}${pub.is_current ? '.' : ' (a newer publication exists).'}`)
  } else {
    lines.push('The publication this case was screened under is not recorded.')
  }
  return lines
}
