import { useMemo, useState } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table, statusTone } from '../ui'
import { dt, int, num, pct, str } from '../fmt'
import { StrategyDrawer } from './StrategyDrawer'

const STATUSES = ['all', 'candidate', 'paper', 'qualified', 'rejected', 'suspended']

function Funnel({ lab, items }: { lab: Rec; items: Rec[] }) {
  const names = lab.stage_names as Record<string, string>
  const active = (lab.active_by_stage ?? {}) as Record<string, number>
  const stages = Object.keys(names).map(Number).sort((a, b) => a - b)
  const reached = (s: number) => items.filter((x) => x.stage >= s).length
  const max = Math.max(1, items.length, ...stages.map((s) => active[String(s)] ?? 0))
  return (
    <div>
      {stages.map((s) => {
        const n = active[String(s)] ?? 0
        const r = reached(s)
        return (
          <div className="funnel-row" key={s}>
            <span className="dim">{s}</span>
            <span>{names[String(s)]}</span>
            <div className="funnel-bar" title={`${r} strategies passed stage ${s} (any status); ${n} currently active here`}>
              <div style={{ width: `${(r / max) * 100}%`, background: '#2b5d94' }} />
              <div style={{ width: `${(n / max) * 100}%`, background: 'var(--info)', marginTop: -14 }} />
            </div>
            <span style={{ textAlign: 'right' }}>{n} / {r}</span>
          </div>
        )
      })}
      <div className="note">Right column: active (non-rejected) at this stage / total strategies that reached at least this stage (incl. rejected). Stage = highest stage passed.</div>
    </div>
  )
}

export function Lab() {
  const lab = usePoll<Rec>('/api/lab', 20000)
  const strats = usePoll<Rec>('/api/strategies?limit=500', 20000)
  const exps = usePoll<Rec>('/api/experiments?limit=100', 20000)
  const grave = usePoll<Rec>('/api/graveyard?limit=200', 20000)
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
      <h2>Strategy Lab</h2>
      <Gate poll={lab}>
        {(l) => (
          <>
            <div className="grid g2" style={{ marginBottom: 12 }}>
              <Card title="Validation pipeline funnel (12 stages)">
                <Funnel lab={l} items={items} />
              </Card>
              <div>
                <Card title="Running jobs / experiments">
                  <Table head={['Job', 'Started (UTC)']} empty="No running jobs." rows={(l.running_jobs as Rec[]).map((j) => [j.name, dt(j.started_at)])} />
                  <h3 style={{ margin: '10px 0 4px' }}>Experiment status</h3>
                  <div className="row">
                    {Object.keys(l.experiment_status ?? {}).length === 0 && <span className="empty">No experiments yet.</span>}
                    {Object.entries(l.experiment_status ?? {}).map(([k, v]) => (
                      <Badge key={k} tone="info">
                        {k}: {String(v)}
                      </Badge>
                    ))}
                  </div>
                  <h3 style={{ margin: '10px 0 4px' }}>By style</h3>
                  <Table head={['Style', 'Status', 'Count']} empty="No data yet." rows={(l.by_style as [string, string, number][]).map(([a, b, c]) => [a, b, int(c)])} />
                </Card>
              </div>
            </div>
            <Card title="Hypotheses">
              <Table
                head={['ID', 'Statement', 'Experiments', 'Passed stage 1', 'Stage-1 pass rate']}
                rows={(l.hypotheses as Rec[]).map((h) => [h.id, <span style={{ whiteSpace: 'normal' }}>{h.statement}</span>, int(h.n_experiments), int(h.n_passed_stage1), h.n_experiments > 0 ? pct(h.n_passed_stage1 / h.n_experiments, 0) : '—'])}
              />
            </Card>
          </>
        )}
      </Gate>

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
              head={['ID', 'Name', 'Instrument', 'TF', 'Style', 'Stage', 'Status', 'Compat', 'Train PF', 'Train trades', 'Updated']}
              empty="No strategies match."
              rows={filtered.map((s) => [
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
                num(s.summary?.train?.profit_factor, 2),
                int(s.summary?.train?.n_trades),
                dt(s.updated_at),
              ])}
            />
          )}
        </Gate>
      </Card>

      <div className="grid g2">
        <Card title="Experiments (latest 100)">
          <Gate poll={exps}>
            {(e) => (
              <Table
                head={['ID', 'Hypothesis', 'Inst', 'TF', 'Status', 'Net', 'PF', 'Trades', 'Reason']}
                empty="No experiments yet."
                rows={(e.items as Rec[]).map((x) => [int(x.id), x.hypothesis_id, x.instrument, x.timeframe, <Badge tone={statusTone(x.status)}>{x.status}</Badge>, num(x.metrics?.net_profit, 2), num(x.metrics?.profit_factor, 2), int(x.metrics?.n_trades), str(x.rejection_reason)])}
              />
            )}
          </Gate>
        </Card>
        <Card title="Graveyard" right={grave.data ? <span className="dim">{grave.data.total} rejected</span> : null}>
          <Gate poll={grave}>
            {(g) => (
              <>
                <div className="row">
                  {Object.keys(g.by_stage ?? {}).length === 0 && <span className="empty">No failures recorded.</span>}
                  {Object.entries(g.by_stage ?? {}).map(([k, v]) => (
                    <Badge key={k} tone="bad">
                      stage {k} ({lab.data?.stage_names?.[k] ?? '?'}): {String(v)}
                    </Badge>
                  ))}
                </div>
                <Table
                  head={['Strat', 'Family', 'Inst/TF', 'Failed stage', 'Reason']}
                  empty="Graveyard is empty."
                  rows={(g.items as Rec[]).map((x) => [
                    <a onClick={() => setOpen(x.strategy_id)} style={{ cursor: 'pointer', color: 'var(--info)' }}>
                      {x.strategy_id}
                    </a>,
                    x.family,
                    `${x.instrument} ${x.timeframe}`,
                    `${x.failed_stage} ${lab.data?.stage_names?.[String(x.failed_stage)] ?? ''}`,
                    <span style={{ whiteSpace: 'normal' }}>{x.reason}</span>,
                  ])}
                />
              </>
            )}
          </Gate>
        </Card>
      </div>
      {open !== null && <StrategyDrawer id={open} onClose={() => setOpen(null)} />}
    </>
  )
}
