import { useState } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Pager, Table } from '../ui'
import { dt, str } from '../fmt'
import { StrategyDrawer } from './StrategyDrawer'

const LIMIT = 50

export function Graveyard() {
  const [offset, setOffset] = useState(0)
  const [stage, setStage] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const qs = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) })
  if (stage) qs.set('stage', stage)
  const poll = usePoll<Rec>(`/api/graveyard?${qs}`, 20000)
  const lab = usePoll<Rec>('/api/lab', 60000)
  const names: Record<string, string> = lab.data?.stage_names ?? {}
  return (
    <>
      <h2>Strategy Graveyard</h2>
      <Gate poll={poll}>
        {(g) => (
          <Card
            title={`Rejected strategies (${g.total ?? 0})`}
            right={
              <select value={stage} onChange={(e) => { setStage(e.target.value); setOffset(0) }} data-testid="gy-stage">
                <option value="">all failed stages</option>
                {Object.keys(names).map((k) => <option key={k} value={k}>{k} {names[k]}</option>)}
              </select>
            }
          >
            <div className="row">
              {Object.keys(g.by_stage ?? {}).length === 0 && <span className="empty">No failures recorded.</span>}
              {Object.entries(g.by_stage ?? {}).map(([k, v]) => (
                <Badge key={k} tone="bad">
                  stage {k} ({names[k] ?? '?'}): {String(v)}
                </Badge>
              ))}
            </div>
            <Table
              head={['ID', 'Strategy', 'Family', 'Inst/TF', 'Params', 'Failed stage', 'Reason', 'Buried (UTC)']}
              empty="Graveyard is empty."
              rows={(g.items as Rec[]).map((x) => [
                String(x.id),
                <a onClick={() => setOpen(x.strategy_id)} style={{ cursor: 'pointer', color: 'var(--info)' }}>
                  #{str(x.strategy_id)}
                </a>,
                x.family,
                `${x.instrument} ${x.timeframe}`,
                <span className="mono dim">{JSON.stringify(x.params)}</span>,
                `${x.failed_stage} ${names[String(x.failed_stage)] ?? ''}`,
                <span style={{ whiteSpace: 'normal' }}>{x.reason}</span>,
                dt(x.created_at),
              ])}
            />
            <Pager total={g.total ?? 0} offset={offset} limit={LIMIT} onChange={setOffset} />
          </Card>
        )}
      </Gate>
      {open !== null && <StrategyDrawer id={open} onClose={() => setOpen(null)} />}
    </>
  )
}
