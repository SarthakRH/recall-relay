import { useEffect, useState } from 'react'
import { request } from '../api/client'
import type { MyTask, Page } from '../api/types'
import { EmptyState, ErrorRecoveryPanel, LoadingState } from '../components/Feedback'
import { Link } from '../components/Link'
import { usePageHeading } from '../lib/focus'

export function MyTasksPage() {
  const heading = usePageHeading()
  const [tasks, setTasks] = useState<MyTask[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    request<Page<MyTask>>('GET', '/tasks').then(
      (page) => active && setTasks(page.results),
      (caught: unknown) => active && setError(caught),
    )
    return () => {
      active = false
    }
  }, [attempt])

  const open = tasks?.filter((t) => t.status === 'open') ?? []
  const done = tasks?.filter((t) => t.status !== 'open') ?? []

  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        My tasks
      </h1>
      <p className="muted">Evidence requests assigned to you in this workspace. Holds to acknowledge appear on each case.</p>
      {error ? (
        <ErrorRecoveryPanel
          error={error}
          title="Tasks could not be loaded"
          onRetry={() => {
            setError(null)
            setTasks(null)
            setAttempt((n) => n + 1)
          }}
        />
      ) : null}
      {!tasks && !error ? <LoadingState label="Loading tasks…" /> : null}
      {tasks && tasks.length === 0 ? <EmptyState title="Nothing is assigned to you." /> : null}
      {open.length ? (
        <section className="card" aria-labelledby="open-tasks">
          <h2 id="open-tasks">Open ({open.length})</h2>
          <ul className="task-list">
            {open.map((task) => (
              <li key={task.id} className="task">
                <p>{task.question}</p>
                <p className="small muted">
                  Stock <code>{task.external_id}</code> · CPSC {task.recall_number} · fields {task.requested_fields.join(', ')}
                </p>
                <Link to={`/cases/${task.case_id}`}>Open the case to answer</Link>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {done.length ? (
        <details>
          <summary>{done.length} answered</summary>
          <ul>
            {done.map((task) => (
              <li key={task.id} className="small">
                <Link to={`/cases/${task.case_id}`}>{task.question}</Link>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </>
  )
}
