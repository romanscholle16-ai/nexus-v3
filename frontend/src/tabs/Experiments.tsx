import { useState } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Pager, Table, statusTone } from '../ui'
import { dt, int, num, pct, str } from '../fmt'

const LIMIT = 50
const FAMILIES = ['bollinger_reversion', 'donchian_breakout', 'ema_trend', 'mtf_pullback', 'opening_range', 'rsi_pullback', 'squeeze_breakout', 'ts_momentum', 'volume_breakout', 'zscore_reversion']

export function Experiments() {
  const [offset, setOffset] = useState(0)
  const [status, setStatus] = useState('')
  const [family, setFamily] = useState('')
  const qs = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) })
  if (status) qs.set('status', status)
  if (family) qs.set('family', family)
  const poll = usePoll<Rec>(`/api/experiments?${qs}`, 20000)
  const lab = usePoll<Rec>('/api/lab', 60000)
  const statuses = Object.keys(lab.data?.experiment_status ?? {})
  return (
    <>
      <h2>Experiment History</h2>
      <Card
        title="Experiments"
        right={
          <div className="row" style={{ marginBottom: 0 }}>
            <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0) }} data-testid="exp-status">
              <option value="">all statuses</option>
              {statuses.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <select value={family} onChange={(e) => { setFamily(e.target.value); setOffset(0) }} data-testid="exp-family">
              <option value="">all families</option>
              {FAMILIES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
        }
      >
        <Gate poll={poll}>
          {(e) => (
            <>
              <Table
                head={['ID', 'Family', 'Inst', 'TF', 'Origin', 'Params', 'Status', 'Net', 'PF', 'Sharpe', 'MaxDD', 'Trades', 'Reason', 'Created']}
                empty="No experiments match."
                rows={(e.items as Rec[]).map((x) => [int(x.id), x.family, x.instrument, x.timeframe, str(x.origin), <span className="mono dim">{JSON.stringify(x.params)}</span>, <Badge tone={statusTone(x.status)}>{x.status}</Badge>, num(x.metrics?.net_profit, 2), num(x.metrics?.profit_factor, 2), num(x.metrics?.sharpe, 2), pct(x.metrics?.max_drawdown), int(x.metrics?.n_trades), str(x.rejection_reason), dt(x.created_at)])}
              />
              <Pager total={e.total ?? 0} offset={offset} limit={LIMIT} onChange={setOffset} />
            </>
          )}
        </Gate>
      </Card>
    </>
  )
}
