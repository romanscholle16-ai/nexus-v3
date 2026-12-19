import type { ReactNode } from 'react'
import type { Rec } from '../api'
import { Badge, KV, Table, statusTone } from '../ui'
import { age, ageOfTs, auto, d10, dt, int, money, num, pct, price, str, DASH } from '../fmt'

export function ageClass(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return ''
  return sec > 900 ? 'vstale' : sec > 120 ? 'stale' : ''
}

export function Verification({ spec }: { spec: Rec }) {
  const v = spec?.verification
  if (!v) return <div className="empty">No spec verification data.</div>
  const entries = Object.entries(v.fields ?? {}) as [string, string][]
  return (
    <>
      {!v.fully_verified && (
        <div className="banner warn">
          Spec not fully verified: {(v.unverified ?? []).length} unverified field(s) ({(v.unverified ?? []).join(', ')}). Simulation uses conservative estimates.
        </div>
      )}
      <div className="row">
        {entries.map(([k, s]) => (
          <Badge key={k} tone={statusTone(s)} title={s}>
            {k}: {s}
          </Badge>
        ))}
      </div>
      <div className="note">spec v{str(spec.version)}</div>
    </>
  )
}

export function StrategyTable({ rows, onOpen }: { rows: Rec[]; onOpen?: (id: number) => void }) {
  return (
    <Table
      className={onOpen ? 'clickable' : ''}
      head={['ID', 'Name', 'Stage', 'Status', 'TF', 'Style', 'Compat']}
      empty="No active strategies yet."
      rows={rows.map((s) => [
        <a onClick={() => onOpen?.(s.id)}>{s.id}</a>,
        s.name,
        int(s.stage),
        <Badge tone={statusTone(s.status)}>{s.status}</Badge>,
        s.timeframe,
        s.style,
        num(s.compat_score, 2),
      ])}
    />
  )
}

export function PositionsTable({ rows }: { rows: Rec[] }) {
  return (
    <Table
      head={['ID', 'Strat', 'Side', 'Qty', 'Entry', 'Stop', 'TP', 'Risk', 'Opened']}
      empty="No open paper positions."
      rows={rows.map((p) => [int(p.id), int(p.strategy_id), p.side > 0 ? 'long' : 'short', num(p.qty, 4), price(p.entry_price), price(p.stop_price), price(p.take_profit), money(p.risk_amount), dt(p.opened_at)])}
    />
  )
}

export function SignalsTable({ rows }: { rows: Rec[] }) {
  return (
    <Table
      head={['Strat', 'Bar (UTC)', 'Signal', 'Action']}
      empty="No signals yet."
      rows={rows.map((s) => [int(s.strategy_id), dt(s.bar_ts), s.signal > 0 ? 'long' : s.signal < 0 ? 'short' : 'flat', str(s.action)])}
    />
  )
}

export function TfChips({ by }: { by: Record<string, number> }) {
  const e = Object.entries(by ?? {})
  if (!e.length) return <div className="empty">No experiments yet.</div>
  return (
    <div className="row">
      {e.map(([tf, n]) => (
        <Badge key={tf} tone="info">
          {tf}: {n}
        </Badge>
      ))}
    </div>
  )
}

export function QuoteBlock({ q, extra }: { q: Rec | null; extra?: ReactNode }) {
  if (!q) return <div className="empty">No quote yet.</div>
  const a = ageOfTs(q.ts)
  const spread = q.bid != null && q.ask != null && q.bid + q.ask > 0 ? ((q.ask - q.bid) / ((q.ask + q.bid) / 2)) * 1e4 : null
  return (
    <>
      <KV
        rows={[
          ['Last', price(q.last)],
          ['Bid', price(q.bid)],
          ['Ask', price(q.ask)],
          ['Spread (bps)', spread === null ? DASH : num(spread, 3)],
          ['Funding rate', q.funding_rate == null ? DASH : pct(q.funding_rate, 4)],
          ['Regime', str(q.regime)],
          ['Volatility', q.volatility == null ? DASH : pct(q.volatility, 3)],
          ['Source', str(q.source)],
          ['Quote age', <span className={a !== null && a > 120 ? 'warn-t' : ''}>{age(a)}</span>],
        ]}
      />
      {extra}
    </>
  )
}

export function PaperResults({ i }: { i: Rec }) {
  return <KV rows={[['Closed paper trades', int(i.paper_closed_trades)], ['Paper net P&L', money(i.paper_net_pnl)], ['Rejected strategies', int(i.rejected_count)]]} />
}

export { auto, d10 }
