import type { ReactNode } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, Empty, Gate, KV, Table, statusTone } from '../ui'
import { auto, bool, dt, int, money, num, pct, sig, str, DASH } from '../fmt'

export function Metrics({ m }: { m: Rec | null | undefined }) {
  if (!m || typeof m !== 'object') return <Empty>No metrics.</Empty>
  const rows: [string, ReactNode][] = Object.entries(m)
    .filter(([, v]) => typeof v !== 'object' || v === null)
    .map(([k, v]) => [k, auto(k, v)])
  const nested = Object.entries(m).filter(([, v]) => v && typeof v === 'object')
  return (
    <>
      <KV rows={rows} />
      {nested.map(([k, v]) => (
        <div key={k} style={{ marginTop: 6 }}>
          <span className="dim">{k}: </span>
          <span className="mono">{Object.entries(v as Rec).map(([a, b]) => `${a}=${auto(a, b)}`).join('  ')}</span>
        </div>
      ))}
    </>
  )
}

function Reason({ r }: { r: Rec }) {
  const reason = r.details?.reason
  return reason ? <div className="banner bad" style={{ marginTop: 8 }}>Reason: {reason}</div> : null
}

function paramStr(p: Rec | undefined) {
  return p ? Object.entries(p).map(([k, v]) => `${k}=${v}`).join(' ') : DASH
}

function StageBody({ r }: { r: Rec }) {
  const d: Rec = r.details ?? {}
  switch (r.stage) {
    case 1:
      return <Metrics m={d.train_metrics} />
    case 2:
      return <KV rows={[['Trades (train+valid)', int(d.n_trades_trainvalid)], ['Required', int(d.required)]]} />
    case 3: {
      const nb: Rec[] = d.neighbors ?? []
      return (
        <>
          <KV
            rows={[
              ['Neighbours profitable', pct(d.frac_profitable, 0)],
              ['Median neighbour SR', sig(d.median_neighbor_sr)],
              ['Base SR', sig(d.base_sr)],
              ['Configs tested', int(d.n_configs)],
              ['PBO', d.pbo ? num(d.pbo.pbo, 3) : DASH],
              ['PBO splits', int(d.pbo?.n_splits)],
              ['PBO median logit', d.pbo ? num(d.pbo.median_logit, 3) : DASH],
            ]}
          />
          <h3 style={{ margin: '10px 0 4px' }}>Parameter neighbours</h3>
          <Table
            head={['Params', 'Net profit', 'SR (daily)', 'PF']}
            empty="No neighbour data."
            rows={nb.map((n) => [paramStr(n.params), money(n.net_profit), sig(n.sr_daily), num(n.pf, 2)])}
          />
        </>
      )
    }
    case 4: {
      const folds: Rec[] = d.folds ?? []
      return (
        <>
          <KV
            rows={[
              ['Positive folds', pct(d.positive_frac, 0)],
              ['Aggregate OOS profit', money(d.aggregate_oos_profit)],
              ['Embargo bars', int(d.embargo_bars)],
              ['DSR', d.dsr ? num(d.dsr.dsr, 3) : DASH],
              ['DSR trials', int(d.dsr?.n_trials)],
              ['DSR SR / SR0', d.dsr ? `${sig(d.dsr.sr)} / ${sig(d.dsr.sr0)}` : DASH],
              ['Skew / kurtosis', d.dsr ? `${num(d.dsr.skew, 2)} / ${num(d.dsr.kurtosis, 2)}` : DASH],
            ]}
          />
          <h3 style={{ margin: '10px 0 4px' }}>Walk-forward folds</h3>
          <Table
            head={['Fold', 'In-sample', 'Out-of-sample', 'Chosen params', 'Net', 'Trades', 'PF', 'Return']}
            empty="No folds."
            rows={folds.map((f) => [
              int(f.fold),
              `${String(f.is?.[0]).slice(0, 10)} → ${String(f.is?.[1]).slice(0, 10)}`,
              `${String(f.oos?.[0]).slice(0, 10)} → ${String(f.oos?.[1]).slice(0, 10)}`,
              paramStr(f.params),
              <span className={f.net_profit > 0 ? 'pos' : f.net_profit < 0 ? 'neg' : ''}>{money(f.net_profit)}</span>,
              int(f.n_trades),
              num(f.pf, 2),
              pct(f.ret),
            ])}
          />
        </>
      )
    }
    case 5:
      return (
        <>
          <KV rows={[['Train+valid SR', sig(d.trainvalid_sr)], ['Holdout SR', sig(d.holdout_sr)]]} />
          <h3 style={{ margin: '10px 0 4px' }}>Holdout metrics (evaluated once)</h3>
          <Metrics m={d.holdout} />
        </>
      )
    case 6:
      return (
        <>
          <KV rows={[['Cost multiplier', `${num(d.cost_mult, 1)}x`]]} />
          <h3 style={{ margin: '10px 0 4px' }}>Metrics under stressed costs</h3>
          <Metrics m={d.metrics} />
        </>
      )
    case 7: {
      const by: Rec[] = d.by_regime ?? []
      return (
        <>
          <KV rows={[['Positive regimes', int(d.positive_regimes)], ['Concentration', num(d.concentration, 2)]]} />
          <Table head={['Regime', 'Net P&L', 'Trades']} empty="No regime data." rows={by.map((x) => [str(x.regime), <span className={x.sum > 0 ? 'pos' : 'neg'}>{money(x.sum)}</span>, int(x.count)])} />
        </>
      )
    }
    case 8: {
      const mc: Rec = d.monte_carlo ?? {}
      const bs: Rec = d.bootstrap_sharpe ?? {}
      return (
        <>
          <h3 style={{ marginBottom: 4 }}>Monte Carlo (trade bootstrap)</h3>
          <KV rows={Object.entries(mc).map(([k, v]) => [k, auto(k, v)])} />
          <h3 style={{ margin: '10px 0 4px' }}>Block-bootstrap Sharpe</h3>
          <KV rows={Object.entries(bs).map(([k, v]) => [k, typeof v === 'number' ? sig(v) : str(v)])} />
        </>
      )
    }
    case 9:
      return (
        <KV
          rows={[
            ['Dataset hash OK', bool(d.dataset_hash_ok)],
            ['Deterministic re-run', bool(d.deterministic)],
            ['Max gross diff', sig(d.max_gross_diff)],
            ['Max fee diff', sig(d.max_fee_diff)],
            ['Ledger end', money(d.ledger_end)],
            ['Equity end', money(d.equity_end)],
            ['Ledger diff', sig(d.ledger_diff)],
            ['Passed', bool(d.passed)],
          ]}
        />
      )
    case 10: {
      const checks = Object.entries((d.checks ?? {}) as Rec)
      return (
        <>
          <KV rows={[['Compat score', d.score == null ? DASH : pct(d.score, 0)], ['Hard checks passed', bool(d.passed)]]} />
          <h3 style={{ margin: '10px 0 4px' }}>Real-time compatibility checklist</h3>
          {checks.map(([k, c]) => (
            <div className="check" key={k}>
              <Badge tone={c.ok ? 'ok' : 'bad'}>{c.ok ? 'OK' : 'FAIL'}</Badge>
              <b className="mono" style={{ minWidth: 150 }}>{k}</b>
              <span className="dim">{c.detail}</span>
            </div>
          ))}
        </>
      )
    }
    default:
      return <KV rows={Object.entries(d).filter(([, v]) => typeof v !== 'object').map(([k, v]) => [k, auto(k, v)])} />
  }
}

export function StrategyDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const poll = usePoll<Rec>(`/api/strategies/${id}`, 30000)
  return (
    <>
      <div className="drawer-bg" onClick={onClose} />
      <aside className="drawer" data-testid="strategy-drawer">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h2 style={{ margin: 0 }}>Strategy #{id}</h2>
          <button onClick={onClose}>Close</button>
        </div>
        <Gate poll={poll}>
          {(d) => {
            const s: Rec = d.strategy
            const e: Rec | null = d.experiment
            return (
              <>
                <Card title={s.name} right={<Badge tone={statusTone(s.status)}>{s.status}</Badge>}>
                  <KV
                    rows={[
                      ['Family', s.family],
                      ['Instrument', s.instrument],
                      ['Portfolio', s.portfolio],
                      ['Timeframe', s.timeframe],
                      ['Style', s.style],
                      ['Stage reached', int(s.stage)],
                      ['Compat score', num(s.compat_score, 2)],
                      ['Params', paramStr(s.params)],
                      ['Created', dt(s.created_at)],
                      ['Updated', dt(s.updated_at)],
                    ]}
                  />
                  {d.graveyard && (
                    <div className="banner bad" style={{ marginTop: 8 }}>
                      Graveyard: failed at stage {d.graveyard.failed_stage}. {d.graveyard.reason}
                    </div>
                  )}
                </Card>
                {e && (
                  <Card title="Originating experiment">
                    <KV
                      rows={[
                        ['Experiment', `#${e.id}`],
                        ['Hypothesis', e.hypothesis_id],
                        ['Origin', e.origin],
                        ['Status', e.status],
                        ['Train', `${String(e.train?.[0]).slice(0, 10)} → ${String(e.train?.[1]).slice(0, 10)}`],
                        ['Validation end', String(e.valid_end).slice(0, 10)],
                        ['Holdout end', String(e.holdout_end).slice(0, 10)],
                        ['Fill model', e.execution_assumptions?.fill],
                        ['Spread / slippage bps', `${e.execution_assumptions?.spread_bps} / ${e.execution_assumptions?.slippage_bps}`],
                        ['Taker / maker fee', `${pct(e.execution_assumptions?.taker_fee, 3)} / ${pct(e.execution_assumptions?.maker_fee, 3)}`],
                        ['Risk per trade', pct(e.execution_assumptions?.risk_per_trade)],
                        ['Capital', money(e.execution_assumptions?.capital)],
                      ]}
                    />
                  </Card>
                )}
                {(d.stage_reports as Rec[]).length === 0 && <Empty>No stage reports yet.</Empty>}
                {(d.stage_reports as Rec[]).map((r, i) => (
                  <Card
                    key={i}
                    title={`Stage ${r.stage}: ${String(r.name).replace(/_/g, ' ')}`}
                    right={
                      <>
                        <Badge tone={r.passed ? 'ok' : 'bad'}>{r.passed ? 'PASS' : 'FAIL'}</Badge> <span className="dim mono">{dt(r.created_at)}</span>
                      </>
                    }
                  >
                    <StageBody r={r} />
                    <Reason r={r} />
                  </Card>
                ))}
              </>
            )
          }}
        </Gate>
      </aside>
    </>
  )
}
