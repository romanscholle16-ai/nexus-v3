import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table } from '../ui'
import { dt, int, num, pct } from '../fmt'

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
  const plan = usePoll<Rec>('/api/research/plan?limit=20', 30000)
  const reg = usePoll<Rec>('/api/regimes', 30000)
  const items: Rec[] = strats.data?.items ?? []
  return (
    <>
      <h2>Strategy Research Lab</h2>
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
            <Card title="Research plan (ranked directions)" right={<span className="dim">top 20 by score</span>}>
              <Gate poll={plan}>
                {(p) => (
                  <Table
                    head={['#', 'Family', 'Portfolio', 'Instrument', 'TF', 'Regime', 'Score', 'Experiments', 'Passed', 'Too-few-trades fails']}
                    empty="No research plan yet."
                    rows={((p.plan ?? []) as Rec[]).map((x, i) => [String(i + 1), x.family, x.portfolio, x.instrument, x.timeframe, x.regime ?? '—', num(x.score, 3), int(x.n_experiments), int(x.n_passed), int(x.too_few_trades_failures)])}
                  />
                )}
              </Gate>
            </Card>
            <Card title="Current market regimes">
              <Gate poll={reg}>
                {(r) => (
                  <Table
                    head={['Instrument', 'TF', 'Regime', 'ADX', 'Vol pct', 'Trend dir', '20-bar return', 'Bar (UTC)']}
                    empty="No regime data yet."
                    rows={((r.current ?? []) as Rec[]).map((x) => [x.instrument, x.timeframe, <Badge tone="info">{x.regime}</Badge>, num(x.adx, 1), pct(x.vol_pct, 0), x.trend_dir > 0 ? 'up' : x.trend_dir < 0 ? 'down' : '—', pct(x.ret_20), dt(x.bar_ts)])}
                  />
                )}
              </Gate>
            </Card>
            <Card title="Hypotheses">
              <Table
                head={['ID', 'Statement', 'Experiments', 'Passed stage 1', 'Stage-1 pass rate']}
                rows={(l.hypotheses as Rec[]).map((h) => [h.id, <span style={{ whiteSpace: 'normal' }}>{h.statement}</span>, int(h.n_experiments), int(h.n_passed_stage1), h.n_experiments > 0 ? pct(h.n_passed_stage1 / h.n_experiments, 0) : '—'])}
              />
            </Card>
          </>
        )}
      </Gate>
    </>
  )
}
