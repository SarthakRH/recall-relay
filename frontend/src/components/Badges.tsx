import { presentKind } from '../lib/kinds'

export function KindBadge({ kind }: { kind: string }) {
  const kindInfo = presentKind(kind)
  return (
    <span className={`badge tone-${kindInfo.tone}`}>
      <span aria-hidden="true">{kindInfo.symbol}</span> {kindInfo.label}
    </span>
  )
}

export function StatusBadge({ label }: { label: string }) {
  return <span className="badge tone-status">{label}</span>
}

export function DemoDataBadge({ mode }: { mode: string }) {
  if (mode !== 'demo') return null
  return <span className="badge tone-demo">Synthetic demo data</span>
}
