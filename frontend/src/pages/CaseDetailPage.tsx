import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../api/client'
import type { EvidenceDraft, HoldDraft } from '../api/assistantRuns'
import type { CaseDetail, ReasonEntry } from '../api/types'
import { KindBadge, StatusBadge } from '../components/Badges'
import { AssistantPanel } from '../components/case/AssistantPanel'
import { CaseTimeline } from '../components/case/CaseTimeline'
import { EvidencePanel } from '../components/case/EvidencePanel'
import { PhotoEvidencePanel } from '../components/case/PhotoEvidencePanel'
import { ClosePanel, HoldWorkflow } from '../components/case/HoldWorkflow'
import { ErrorRecoveryPanel, LoadingState } from '../components/Feedback'
import { usePageHeading } from '../lib/focus'
import { segmentText } from '../lib/highlight'
import { FIELD_LABELS, presentKind } from '../lib/kinds'
import { Link } from '../components/Link'
import { provenanceLines } from '../lib/provenance'

type PageProps = { caseId: string; me: string; tenantId: string }
export function CaseDetailPage(props: PageProps) {
  return <CaseLoader key={`${props.tenantId}:${props.caseId}`} {...props} />
}

function CaseLoader({ caseId, me, tenantId }: PageProps) {
  const [detail, setDetail] = useState<CaseDetail | null>(null)
  const [error, setError] = useState<unknown>(null)

  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    const controller = new AbortController()
    request<CaseDetail>('GET', `/cases/${encodeURIComponent(caseId)}`, { signal: controller.signal }).then(
      (data) => active && setDetail(data),
      (caught: unknown) => active && setError(caught),
    )
    return () => {
      active = false
      controller.abort()
    }
  }, [caseId, attempt])

  function retry() {
    setError(null)
    setDetail(null)
    setAttempt((n) => n + 1)
  }

  if (error) {
    const notFound = error instanceof ApiError && error.status === 404
    return (
      <>
        <h1 tabIndex={-1}>{notFound ? 'Case not found' : 'Case unavailable'}</h1>
        <ErrorRecoveryPanel
          error={error}
          title={notFound ? 'This case is not available in the selected workspace' : 'The case could not be loaded'}
          onRetry={notFound ? undefined : retry}
        />
        <p>
          <Link to="/cases">Back to the review queue</Link>
        </p>
      </>
    )
  }
  if (!detail) return <LoadingState label="Loading case…" />
  return <CaseWorkspace key={`${tenantId}:${JSON.stringify(detail)}`} detail={detail} me={me} tenantId={tenantId} onCase={setDetail} />
}

function CaseWorkspace({ detail, me, tenantId, onCase }: { detail: CaseDetail; me: string; tenantId: string; onCase: (next: CaseDetail) => void }) {
  const [evidenceSuggestion, setEvidenceSuggestion] = useState<EvidenceDraft | undefined>()
  const [holdSuggestion, setHoldSuggestion] = useState<HoldDraft | undefined>()
  const sourceDetails = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    if (evidenceSuggestion) document.getElementById('task-question')?.focus()
  }, [evidenceSuggestion])
  useEffect(() => {
    if (holdSuggestion) document.getElementById('draft-reason')?.focus()
  }, [holdSuggestion])
  const heading = usePageHeading()
  const kind = presentKind(detail.kind)
  const { stock, notice, candidate } = detail
  const next = caseNextStep(detail)
  return (
    <div className="case-workspace">
      <p className="case-back small">
        <Link to="/cases">← Review queue</Link>
      </p>
      <header className="case-header">
        <p className="small muted">Stock <code>{stock.external_id}</code> · CPSC {notice.recall_number}</p>
        <h1 ref={heading} tabIndex={-1}>{stock.product_name}</h1>
        <div className="badge-row">
          <KindBadge kind={detail.kind} />
          <StatusBadge label={detail.status_label} />
        </div>
      </header>

      {detail.stale ? (
        <div className="error-panel" role="alert">
          <p className="error-title">Records changed since this case was screened</p>
          <p>The stock or the notice has a newer revision. Screen again before relying on this comparison.</p>
        </div>
      ) : null}

      <div className="case-overview">
        <section aria-labelledby="comparison-heading" className="card case-findings">
          <h2 id="comparison-heading">What the check found</h2>
          <p>{kind.explanation}</p>
          <p className="muted small">{candidate.reasons.summary}</p>
        </section>
        <section aria-labelledby="next-step-heading" className="card case-next">
          <h2 id="next-step-heading">Next step</h2>
          <p>{next.text}</p>
          {next.href === '/cases'
            ? <Link className="button primary" to={next.href}>{next.label}</Link>
            : <a className="button primary" href={next.href}>{next.label}</a>}
        </section>
      </div>
      <nav className="case-jumps" aria-label="On this case">
        <a href="#case-records" onClick={() => { if (sourceDetails.current) sourceDetails.current.open = true }}>Comparison</a>
        <a href="#assistant-heading">Ask AI</a>
        <a href="#evidence-heading">Evidence</a>
        <a href="#hold-heading">Hold and approvals</a>
        <a href="#timeline-heading">History</a>
      </nav>

      <details id="case-records" className="case-disclosure" ref={sourceDetails}>
        <summary>Stock and recall notice</summary>
        <div className="freshness" role="note">
          <strong>Source</strong>{' '}
          {provenanceLines(notice.provenance).map((line) => (
            <span key={line}>{line} </span>
          ))}
        </div>
        <section className="card" aria-labelledby="identifiers-heading">
        <h2 id="identifiers-heading">Identifier comparison</h2>
        <p className="small">{candidate.reasons.summary}</p>
        <IdentifierComparison entries={candidate.reasons} />
        {candidate.reasons.notes.length ? (
          <ul className="small muted">
            {candidate.reasons.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        ) : null}
        <p className="small muted">Rule {candidate.rule_version}.</p>
        <p className="small muted">
          Case version {detail.version} · Opened by {detail.opened_by} on {new Date(detail.created_at).toLocaleString()} · “{detail.opened_reason}”
        </p>
      </section>

      <div className="evidence-grid">
        <section aria-labelledby="stock-heading" className="card">
          <h2 id="stock-heading">Stock record</h2>
          <p className="small">
            <span className="badge tone-demo">{stock.data_origin ?? 'Origin not recorded'}</span>
          </p>
          <dl className="facts">
            <dt>Stock ID</dt>
            <dd>
              <code>{stock.external_id}</code>
            </dd>
            <dt>Product</dt>
            <dd>{stock.product_name}</dd>
            <dt>Quantity</dt>
            <dd>{stock.quantity}</dd>
            <dt>Location</dt>
            <dd>{stock.location}</dd>
            {Object.entries(FIELD_LABELS).map(([field, label]) => (
              <FactRow key={field} label={label} value={stock.identifiers[field]} />
            ))}
            <FactRow label="Received / observed" value={stock.observed_at} />
          </dl>
          <p className="small muted">
            Revision {stock.revision}
            {stock.is_current ? ' (current)' : ' (a newer revision exists)'} from {stock.source.file_name}, row{' '}
            {stock.source.row_number}.
          </p>
        </section>

        <section aria-labelledby="notice-heading" className="card">
          <h2 id="notice-heading">Public notice</h2>
          <p className="result-title">{notice.title}</p>
          <p className="small">
            Recall date {notice.recall_date ?? 'not stated'} · last published {notice.last_publish_date ?? 'not stated'} ·{' '}
            <a href={notice.notice_url} target="_blank" rel="noreferrer noopener">
              Official notice (opens in a new tab)
            </a>
          </p>
          <h3>Identifiers stated in the notice</h3>
          {notice.identifiers.length === 0 ? (
            <p>No identifiers were extracted. This does not mean no product is affected.</p>
          ) : (
            <ul className="identifier-list">
              {notice.identifiers.map((identifier) => (
                <li key={identifier.id} id={`identifier-${identifier.id}`}>
                  <code>{identifier.value}</code> <span className="small muted">from {identifier.source_field}</span>
                  {identifier.qualifier ? <span className="small block">Qualifier: {identifier.qualifier}</span> : null}
                  {identifier.range_wording ? (
                    <span className="small block">Range wording present; ranges are not expanded.</span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <h3>Description (highlighted where identifiers were found)</h3>
          <p className="notice-text">
            {segmentText(
              notice.description,
              notice.identifiers.filter((i) => i.source_field === 'Description').map((i) => i.span),
            ).map((segment, index) =>
              segment.marked ? <mark key={index}>{segment.text}</mark> : <span key={index}>{segment.text}</span>,
            )}
          </p>
          {notice.hazards.length ? (
            <>
              <h3>Hazard (quoted)</h3>
              {notice.hazards.map((text) => (
                <p key={text} className="notice-text">
                  {text}
                </p>
              ))}
            </>
          ) : null}
          {notice.remedies.length ? (
            <>
              <h3>Remedy (quoted)</h3>
              {notice.remedies.map((text) => (
                <p key={text} className="notice-text">
                  {text}
                </p>
              ))}
            </>
          ) : null}
          <p className="small muted">
            Notice revision {notice.revision}
            {notice.is_current ? ' (current)' : ' (a newer revision exists)'} · payload SHA-256{' '}
            <code className="wrap">{notice.payload_sha256}</code>
          </p>
        </section>
      </div>
      </details>

      <div aria-live="polite" className="visually-hidden">
        Case status {detail.status_label}, version {detail.version}.
      </div>
      <AssistantPanel detail={detail} tenantId={tenantId} onDraft={(draft) => {
        if (draft.status !== 'draft' || draft.case_version !== detail.version) return
        if (draft.kind === 'evidence_request' && detail.available_actions.includes('request_evidence')) setEvidenceSuggestion(draft)
        if (draft.kind === 'internal_hold' && draft.action_ready && detail.available_actions.includes('draft_hold')) setHoldSuggestion(draft)
      }} />
      <EvidencePanel detail={detail} onCase={onCase} suggestion={evidenceSuggestion} />
      <PhotoEvidencePanel key={`${tenantId}:${detail.id}`} detail={detail} tenantId={tenantId} onCase={onCase} />
      <HoldWorkflow detail={detail} me={me} onCase={onCase} suggestion={holdSuggestion} />
      <ClosePanel key={detail.hold ? `hold-${detail.hold.status}` : 'no-hold'} detail={detail} onCase={onCase} />
      <CaseTimeline events={detail.timeline} />
    </div>
  )
}

function caseNextStep(detail: CaseDetail) {
  const can = detail.available_actions
  if (detail.stale) return { text: 'Recheck the stock and notice before using this comparison.', label: 'Open the review queue', href: '/cases' }
  if (detail.status === 'resolved') return { text: 'This review is closed. Read the case history to see the decisions and evidence.', label: 'View history', href: '#timeline-heading' }
  if (detail.hold?.physical_action === 'not_confirmed') return {
    text: can.includes('acknowledge')
      ? 'Record what was actually done with the stock.'
      : 'The hold is recorded. The assigned person still needs to confirm what happened to the stock.',
    label: 'View the hold', href: '#hold-heading',
  }
  if (detail.proposals.some((proposal) => proposal.status === 'pending_review')) return {
    text: 'A hold is proposed and waiting for a reviewer. No hold has been recorded.',
    label: 'View the proposal', href: '#hold-heading',
  }
  return {
    text: 'Compare the product label with the notice. Collect anything missing before making a decision.',
    label: 'View evidence', href: '#evidence-heading',
  }
}

function FactRow({ label, value }: { label: string; value: string | null | undefined }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value ? <code>{value}</code> : <span className="muted">not recorded (unknown)</span>}</dd>
    </>
  )
}

type Row = { key: string; field: string; stock: string; notice: string; result: string; symbol: string; tone: string }

function comparisonRows(reasons: CaseDetail['candidate']['reasons']): Row[] {
  const label = (entry: ReasonEntry) => FIELD_LABELS[entry.field] ?? entry.field
  const quote = (entry: ReasonEntry) =>
    entry.notice_value ? `${entry.notice_value}${entry.qualifier ? ` ${entry.qualifier}` : ''}` : entry.quote ?? ''
  const rows: Row[] = []
  reasons.matched.forEach((entry, i) =>
    rows.push({ key: `m${i}`, field: label(entry), stock: entry.inventory_value ?? '', notice: `${quote(entry)} (${entry.source_field})`, result: 'Matches', symbol: '✓', tone: 'exact' }),
  )
  reasons.partial.forEach((entry, i) =>
    rows.push({ key: `p${i}`, field: label(entry), stock: entry.inventory_value ?? '', notice: `${quote(entry)}: ${entry.relation}`, result: 'Partial', symbol: '≈', tone: 'ambiguous' }),
  )
  reasons.disagreeing.forEach((entry, i) =>
    rows.push({ key: `d${i}`, field: label(entry), stock: entry.inventory_value ?? '', notice: entry.explanation ?? '', result: 'Disagrees', symbol: '✕', tone: 'conflict' }),
  )
  reasons.missing.forEach((entry, i) =>
    rows.push({ key: `x${i}`, field: label(entry), stock: 'not recorded', notice: entry.explanation ?? '', result: 'Unknown', symbol: '?', tone: 'unknown' }),
  )
  return rows
}

function IdentifierComparison({ entries }: { entries: CaseDetail['candidate']['reasons'] }) {
  const rows = comparisonRows(entries)
  return (
    <div className="table-wrap" tabIndex={0} aria-label="Identifier comparison (scrollable)">
      <table>
        <caption className="visually-hidden">Each identifier compared between the stock record and the notice</caption>
        <thead>
          <tr>
            <th scope="col">Field</th>
            <th scope="col">Stock value</th>
            <th scope="col">Notice evidence</th>
            <th scope="col">Result</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              <th scope="row">{row.field}</th>
              <td>{row.stock ? <code>{row.stock}</code> : '—'}</td>
              <td className="small">{row.notice}</td>
              <td>
                <span className={`badge tone-${row.tone}`}>
                  <span aria-hidden="true">{row.symbol}</span> {row.result}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
