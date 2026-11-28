import { useCallback, useEffect, useState } from 'react'
import { request } from '../api/client'
import type { CaseSummary, Page } from '../api/types'
import { KindBadge, StatusBadge } from '../components/Badges'
import { EmptyState, ErrorRecoveryPanel, LoadingState } from '../components/Feedback'
import { ScreeningPanel } from '../components/ScreeningPanel'
import { usePageHeading } from '../lib/focus'
import { Link } from '../components/Link'

const queueFilters = [
  { value: 'active', label: 'In progress' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'all', label: 'All cases' },
] as const
type QueueFilter = (typeof queueFilters)[number]['value']

function fetchCases(after: string | null) {
  return request<Page<CaseSummary>>('GET', `/cases${after ? `?cursor=${encodeURIComponent(after)}` : ''}`)
}

export function CasesPage({ canOperate }: { canOperate: boolean }) {
  const heading = usePageHeading()
  const [cases, setCases] = useState<CaseSummary[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'error' | 'loading-more'>('loading')
  const [error, setError] = useState<unknown>(null)
  const [filter, setFilter] = useState<QueueFilter>('active')
  const [query, setQuery] = useState('')

  const [attempt, setAttempt] = useState(0)

  const apply = useCallback((page: Page<CaseSummary>, append: boolean) => {
    setCases((current) => (append ? [...current, ...page.results] : page.results))
    setCursor(page.has_more ? page.next_cursor : null)
    setState('ready')
  }, [])
  const fail = useCallback((caught: unknown) => {
    setError(caught)
    setState('error')
  }, [])

  useEffect(() => {
    let active = true
    fetchCases(null).then(
      (page) => active && apply(page, false),
      (caught: unknown) => active && fail(caught),
    )
    return () => {
      active = false
    }
  }, [attempt, apply, fail])

  function reload() {
    setState('loading')
    setError(null)
    setAttempt((n) => n + 1)
  }

  function loadMore(after: string) {
    setState('loading-more')
    fetchCases(after).then((page) => apply(page, true), fail)
  }

  const search = query.trim().toLowerCase()
  const matchingCases = cases.filter((entry) => {
    const isResolved = entry.status === 'resolved'
    const inFilter = filter === 'all' || (filter === 'resolved' ? isResolved : !isResolved)
    return inFilter && [entry.product_name, entry.external_id, entry.recall_number, entry.notice_title]
      .some((value) => value.toLowerCase().includes(search))
  })

  return (
    <div className="review-desk">
      <header className="queue-hero">
        <div className="queue-intro">
          <h1 ref={heading} tabIndex={-1}>Recall review</h1>
          <p>Check which products in your stock may be affected by a public recall.</p>
          {canOperate ? <a className="button primary" href="#screening-heading">Check stock against recalls <span aria-hidden="true">↓</span></a> : null}
        </div>
        <div className="scan-field" aria-hidden="true">
          <span className="scan-axis" />
          <span className="scan-point scan-point-one" />
          <span className="scan-point scan-point-two" />
          <span className="scan-center" />
        </div>
      </header>

      <div className="queue-layout">
        <section className="card queue-card" aria-labelledby="queue-heading">
          <h2 id="queue-heading">Review queue</h2>
          <p className="muted small">Open a case to compare the notice with your stock records.</p>

          {state === 'loading' ? <LoadingState label="Loading cases…" /> : null}
          {state === 'error' ? (
            <ErrorRecoveryPanel error={error} title="Cases could not be loaded" onRetry={reload} />
          ) : null}
          {state !== 'loading' && state !== 'error' && cases.length === 0 ? (
            <EmptyState title="No cases yet in this workspace.">
              <p>
                {canOperate ? (
                  <>
                    <Link to="/import">Import stock</Link>, then check it against recalls to find items worth reviewing.
                  </>
                ) : (
                  'A workspace operator can import stock and check it against recalls.'
                )}
              </p>
            </EmptyState>
          ) : null}

          {cases.length > 0 ? (
            <>
              <div className="queue-toolbar">
                <div className="queue-filters" role="group" aria-label="Case status">
                  {queueFilters.map((option) => (
                    <button key={option.value} type="button" aria-pressed={filter === option.value} onClick={() => setFilter(option.value)}>
                      {option.label}
                    </button>
                  ))}
                </div>
                <label className="queue-search">
                  <span className="visually-hidden">Search loaded cases</span>
                  <input type="search" value={query} placeholder="Search loaded cases" onChange={(event) => setQuery(event.target.value)} />
                </label>
              </div>
              {matchingCases.length === 0 ? (
                <p role="status" className="queue-empty muted">No loaded cases match this view. Try another filter{cursor ? ' or load more cases' : ''}.</p>
              ) : <div className="table-wrap queue-table" tabIndex={0} aria-label="Cases (scrollable)">
                <table role="table">
                  <caption className="visually-hidden">Cases in this workspace, newest first</caption>
                  <thead role="rowgroup">
                    <tr role="row">
                      <th scope="col">Stock</th>
                      <th scope="col">What the check found</th>
                      <th scope="col">Status</th>
                      <th scope="col">Notice</th>
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    {matchingCases.map((c) => (
                      <tr key={c.id} role="row">
                        <td role="cell">
                          <Link className="case-link" to={`/cases/${c.id}`}>{c.product_name}</Link>
                          <code className="block muted">{c.external_id}</code>
                          {c.stale ? <span className="badge tone-conflict">Records changed</span> : null}
                        </td>
                        <td role="cell">
                          <KindBadge kind={c.kind} />
                        </td>
                        <td role="cell">
                          <StatusBadge label={c.status_label} />
                        </td>
                        <td role="cell" className="small">
                          CPSC {c.recall_number}
                          <span className="visually-hidden"> {c.notice_title}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>}
            </>
          ) : null}
          {cursor ? (
            <button type="button" className="button secondary" onClick={() => loadMore(cursor)} disabled={state === 'loading-more'}>
              {state === 'loading-more' ? 'Loading…' : 'Load more cases'}
            </button>
          ) : null}

        </section>
        <aside className="card queue-guide" aria-labelledby="guide-heading">
          <h2 id="guide-heading">How it works</h2>
          <ol>
            <li>
              <span className="guide-index" aria-hidden="true">1</span>
              <div><strong>{canOperate ? <Link to="/import">Import stock</Link> : 'Import stock'}</strong><p>Bring in a stock list from a CSV file.</p></div>
            </li>
            <li>
              <span className="guide-index" aria-hidden="true">2</span>
              <div><strong>Check for recalls</strong><p>Compare the list with stored public notices.</p></div>
            </li>
            <li>
              <span className="guide-index" aria-hidden="true">3</span>
              <div><strong>Review the evidence</strong><p>Check the product label and record what people decide or do.</p></div>
            </li>
          </ol>
        </aside>
      </div>
      {canOperate ? <ScreeningPanel canOperate /> : null}
    </div>
  )
}
