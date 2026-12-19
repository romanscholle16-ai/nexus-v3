import { useEffect, useRef, type ReactNode } from 'react'
import { createChart, ColorType, type UTCTimestamp, type IChartApi } from 'lightweight-charts'
import { DASH, cls, parseTs, pct } from './fmt'
import type { Poll } from './api'

export function Card({ title, right, children, className }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cls('card', className)}>
      {(title || right) && (
        <header className="card-h">
          <h3>{title}</h3>
          <div>{right}</div>
        </header>
      )}
      <div className="card-b">{children}</div>
    </section>
  )
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="stat">
      <div className="stat-l">{label}</div>
      <div className={cls('stat-v mono', tone)}>{value}</div>
      {sub !== undefined && <div className="stat-s">{sub}</div>}
    </div>
  )
}

export function Badge({ children, tone = 'dim', title }: { children: ReactNode; tone?: 'ok' | 'warn' | 'bad' | 'dim' | 'info'; title?: string }) {
  return (
    <span className={cls('badge', tone)} title={title}>
      {children}
    </span>
  )
}

export function statusTone(s: string): 'ok' | 'warn' | 'bad' | 'dim' | 'info' {
  switch (s) {
    case 'qualified':
    case 'pass':
    case 'ok':
    case 'VERIFIED':
    case 'OK':
    case 'UP':
      return 'ok'
    case 'paper':
    case 'candidate':
    case 'degraded':
    case 'CONSERVATIVE_ESTIMATE':
    case 'REFERENCE_UNCONFIRMED':
    case 'ESTIMATE':
    case 'STALE':
    case 'WARN':
    case 'DEGRADED':
      return 'warn'
    case 'rejected':
    case 'failed':
    case 'suspended':
    case 'UNVERIFIED':
    case 'UNAVAILABLE':
    case 'MISSING':
    case 'REJECTED':
    case 'DOWN':
    case 'fail':
      return 'bad'
    case 'NOT_APPLICABLE':
      return 'dim'
    default:
      return 'info'
  }
}

export function Empty({ children }: { children?: ReactNode }) {
  return <div className="empty">{children ?? 'No data yet.'}</div>
}

export function Loading() {
  return <div className="empty">Loading…</div>
}

/** Wraps a poll result: spinner first time, inline error otherwise. */
export function Gate<T>({ poll, children }: { poll: Poll<T>; children: (d: T) => ReactNode }) {
  if (poll.data === null) {
    if (poll.error) return <div className="banner bad">Failed to load: {poll.error}</div>
    return <Loading />
  }
  return (
    <>
      {poll.error && <div className="banner warn">Refresh failed ({poll.error}); showing last data.</div>}
      {children(poll.data)}
    </>
  )
}

export function Table({ head, rows, empty = 'No data yet.', className }: { head: ReactNode[]; rows: ReactNode[][]; empty?: string; className?: string }) {
  if (!rows.length) return <Empty>{empty}</Empty>
  return (
    <div className="tbl-wrap">
      <table className={cls('tbl', className)}>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j} className={typeof c === 'string' && /^[-+$\d.,%—]/.test(c) ? 'mono' : undefined}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function KV({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd className="mono">{v ?? DASH}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Progress({ value, tone = 'info' }: { value: number | null; tone?: string }) {
  const v = value === null || !Number.isFinite(value) ? 0 : Math.max(0, Math.min(1, value))
  return (
    <div className="prog">
      <div className={cls('prog-f', tone)} style={{ width: `${v * 100}%` }} />
    </div>
  )
}

/** Correlation heatmap table. */
export function Heatmap({ matrix }: { matrix: Record<string, Record<string, number | null>> }) {
  const keys = Object.keys(matrix)
  if (!keys.length) return <Empty>No correlation data yet.</Empty>
  const color = (v: number | null) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return 'transparent'
    const a = Math.min(1, Math.abs(v))
    return v >= 0 ? `rgba(77,163,255,${0.12 + 0.55 * a})` : `rgba(255,107,107,${0.12 + 0.55 * a})`
  }
  return (
    <div className="tbl-wrap">
      <table className="tbl heat">
        <thead>
          <tr>
            <th />
            {keys.map((k) => (
              <th key={k}>{k}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {keys.map((r) => (
            <tr key={r}>
              <th>{r}</th>
              {keys.map((c) => {
                const v = matrix[r]?.[c] ?? null
                return (
                  <td key={c} className="mono" style={{ background: color(v) }}>
                    {v === null ? DASH : v.toFixed(2)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Monthly returns table from {YYYY-MM: ret}. */
export function MonthlyTable({ monthly }: { monthly?: Record<string, number> | null }) {
  const rows = Object.entries(monthly ?? {}).sort()
  if (!rows.length) return <Empty>No monthly data yet.</Empty>
  return (
    <Table
      head={['Month', 'Return']}
      rows={rows.map(([m, r]) => [m, <span className={r > 0 ? 'pos' : r < 0 ? 'neg' : ''}>{pct(r)}</span>])}
    />
  )
}

/** Equity curve (TradingView lightweight-charts). Points are [naive-UTC iso, value]. */
export function EquityChart({ points, height = 260, baseline }: { points?: [string, number][] | null; height?: number; baseline?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)

  useEffect(() => {
    if (!ref.current) return
    const chart = createChart(ref.current, {
      height,
      width: ref.current.clientWidth || 600,
      layout: { background: { type: ColorType.Solid, color: '#0f141b' }, textColor: '#8b98a9', fontFamily: 'ui-monospace, monospace', fontSize: 11 },
      grid: { vertLines: { color: '#1a222d' }, horzLines: { color: '#1a222d' } },
      rightPriceScale: { borderColor: '#243040' },
      timeScale: { borderColor: '#243040', timeVisible: true },
    })
    chartRef.current = chart
    const series = chart.addAreaSeries({
      lineColor: '#4da3ff',
      topColor: 'rgba(77,163,255,0.30)',
      bottomColor: 'rgba(77,163,255,0.02)',
      lineWidth: 2,
    })
    const seen = new Set<number>()
    const data: { time: UTCTimestamp; value: number }[] = []
    for (const [ts, v] of points ?? []) {
      const t = parseTs(ts)
      if (t === null || typeof v !== 'number') continue
      const sec = Math.floor(t / 1000)
      if (seen.has(sec)) continue
      seen.add(sec)
      data.push({ time: sec as UTCTimestamp, value: v })
    }
    data.sort((a, b) => a.time - b.time)
    series.setData(data)
    if (baseline !== undefined) series.createPriceLine({ price: baseline, color: '#6b7a8c', lineStyle: 2, lineWidth: 1, title: 'start' })
    chart.timeScale().fitContent()
    const ro = new ResizeObserver(() => ref.current && chart.applyOptions({ width: ref.current.clientWidth }))
    ro.observe(ref.current)
    return () => {
      ro.disconnect()
      chart.remove()
      chartRef.current = null
    }
  }, [points, height, baseline])

  if (!points || !points.length) return <Empty>No equity data yet.</Empty>
  return (
    <>
      <div ref={ref} className="chart" data-testid="equity-chart" />
      {points.length < 2 && <div className="note">Only {points.length} data point so far - curve builds as paper/simulated equity accrues.</div>}
    </>
  )
}

export function Pager({ total, offset, limit, onChange }: { total: number; offset: number; limit: number; onChange: (o: number) => void }) {
  const from = total === 0 ? 0 : offset + 1
  const to = Math.min(total, offset + limit)
  return (
    <div className="row" style={{ marginTop: 8 }}>
      <button disabled={offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))} data-testid="pg-prev">
        Prev
      </button>
      <button disabled={offset + limit >= total} onClick={() => onChange(offset + limit)} data-testid="pg-next">
        Next
      </button>
      <span className="dim mono">
        {from}-{to} of {total}
      </span>
    </div>
  )
}

/** Gauge: current usage vs limit (both fractions or counts). */
export function Gauge({ label, value, limit, fmt }: { label: string; value: number | null | undefined; limit: number | null | undefined; fmt: (v: number) => string }) {
  const ok = typeof value === 'number' && typeof limit === 'number' && limit > 0
  const frac = ok ? value / limit : null
  const tone = frac === null ? 'info' : frac >= 1 ? 'bad' : frac >= 0.75 ? 'warn' : 'ok'
  return (
    <div style={{ marginBottom: 10 }}>
      <div className="row" style={{ marginBottom: 0, justifyContent: 'space-between' }}>
        <span>{label}</span>
        <span className="mono">
          {typeof value === 'number' ? fmt(value) : DASH} / {typeof limit === 'number' ? fmt(limit) : DASH}
          {frac !== null && <span className="dim"> ({(frac * 100).toFixed(0)}%)</span>}
        </span>
      </div>
      <Progress value={frac} tone={tone} />
    </div>
  )
}
