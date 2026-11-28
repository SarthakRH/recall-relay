import type { TimelineEvent } from '../../api/types'
import { timelineLabel } from '../../lib/stages'

export function CaseTimeline({ events }: { events: TimelineEvent[] }) {
  return (
    <section className="card" aria-labelledby="timeline-heading">
      <h2 id="timeline-heading">Timeline</h2>
      <p className="small muted">Append-only audit history, oldest first.</p>
      {events.length === 0 ? (
        <p>No recorded events.</p>
      ) : (
        <ol className="timeline">
          {events.map((event) => (
            <li key={event.id} className={`timeline-item action-${event.action.replace('.', '-')}`}>
              <p className="timeline-title">{timelineLabel(event.action)}</p>
              <p className="small muted">
                <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time> · {event.actor}
                {event.case_version !== null ? ` · case version ${event.case_version}` : ''}
              </p>
              {typeof event.metadata.reason === 'string' ? <p className="small">Reason: {event.metadata.reason}</p> : null}
              {typeof event.metadata.resolution === 'string' ? (
                <p className="small">Resolution: {event.metadata.resolution}</p>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
