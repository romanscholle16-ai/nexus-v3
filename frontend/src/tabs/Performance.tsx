import { useMemo, useState } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table, statusTone } from '../ui'
import { dt, int, num, pct, signCls } from '../fmt'
import { StrategyDrawer } from './StrategyDrawer'

const STATUSES = ['all', 'candidate', 'paper', 'qualified', 'rejected', 'suspended']

export function Performance() {
  const strats = usePoll<Rec>('/api/strategies?limit=500', 20000)
  const [status, setStatus] = useState('all')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const items: Rec[] = strats.data?.items ?? []
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: items.length }
    for (const s of items) c[s.status] = (c[s.status] ?? 0) + 1
    return c
  }, [items])
  const filtered = items.filter((s) => (status === 'all' || s.status === status) && (!q || `${s.name} ${JSON.stringify(s.params)} ${s.family}`.toLowerCase().includes(q.toLowerCase())))
  return (
    <>
      <h2>Strategy Performance</h2>
      <div className="note" style={{ marginBottom: 8 }}>Metrics shown are in-sample TRAIN-window backtest summaries. Click a strategy ID for full stage reports, validation and holdout results.</div>
      <Card
        title={`Strategies (${filtered.length}${strats.data ? ` of ${strats.data.total}` : ''})`}
        right={
          <div className="row" style={{ marginBottom: 0 }}>
            {STATUSES.map((s) => (
              <span key={s} className={'chip' + (status === s ? ' on' : '')} onClick={() => setStatus(s)} data-testid={`filter-${s}`}>
                <Badge tone={s === 'all' ? 'info' : statusTone(s)}>
                  {s} {counts[s] ?? 0}
                </Badge>
              </span>
            ))}
            <input type="text" placeholder="search name / params" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} />
          </div>
        }
      >
        <Gate poll={strats}>
          {() => (
            <Table
              className="clickable"
              head={['ID', 'Name', 'Instrument', 'TF', 'Style', 'Stage', 'Status', 'Compat', 'Train net', 'Train PF', 'Train Sharpe', 'Train maxDD', 'Train trades', 'Updated']}
              empty="No strategies match."
              rows={filtered.map((s) => {
                const t = s.summary?.train
                return [
                  <a onClick={() => setOpen(s.id)} style={{ cursor: 'pointer', color: 'var(--info)' }}>
                    {s.id}
                  </a>,
                  s.name,
                  s.instrument,
                  s.timeframe,
                  s.style,
                  int(s.stage),
                  <Badge tone={statusTone(s.status)}>{s.status}</Badge>,
                  num(s.compat_score, 2),
                  <span className={signCls(t?.net_profit)}>{num(t?.net_profit, 2)}</span>,
                  num(t?.profit_factor, 2),
                  num(t?.sharpe, 2),
                  pct(t?.max_drawdown),
                  int(t?.n_trades),
                  dt(s.updated_at),
                ]
              })}
            />
          )}
        </Gate>
      </Card>
      {open !== null && <StrategyDrawer id={open} onClose={() => setOpen(null)} />}
    </>
  )
}
