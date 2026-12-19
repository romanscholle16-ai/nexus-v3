import { useState } from 'react'
import { usePoll, type Rec } from '../api'
import { Badge, Card, EquityChart, Gate, Heatmap, KV, MonthlyTable, Stat, Table } from '../ui'
import { bool, money, num, pct, int, signCls, DASH } from '../fmt'
import { Metrics } from './StrategyDrawer'

const NAMES = ['crypto', 'index', 'combined'] as const

export function Portfolio() {
  const [name, setName] = useState<(typeof NAMES)[number]>('combined')
  const poll = usePoll<Rec>(`/api/portfolio/${name}`, 25000)
  return (
    <>
      <h2>Portfolio</h2>
      <div className="row">
        {NAMES.map((n) => (
          <button key={n} className={name === n ? 'primary' : ''} onClick={() => setName(n)} data-testid={`pf-${n}`}>
            {n}
          </button>
        ))}
      </div>
      <Gate poll={poll}>
        {(d) => {
          const perf: Rec = d.paper_performance ?? {}
          const bt: Rec = d.backtest_portfolio ?? {}
          const accs = Object.entries((d.paper_accounts ?? {}) as Rec)
          const exp = Object.entries((d.exposure_notional ?? {}) as Record<string, number>)
          const alloc = Object.entries((d.allocation ?? {}) as Record<string, number>)
          const start = d.paper_equity_curve?.[0]?.[1]
          return (
            <>
              <div className="stats" style={{ marginBottom: 12 }}>
                <Stat label="Total paper equity" value={money(perf.current_equity)} />
                <Stat label="Total growth" value={pct(perf.total_growth)} tone={signCls(perf.total_growth)} />
                <Stat label="Current month" value={pct(perf.current_month_return)} tone={signCls(perf.current_month_return)} />
                <Stat label="Max drawdown" value={pct(perf.max_drawdown)} />
                <Stat label="Current drawdown" value={pct(perf.current_drawdown)} />
              </div>
              <div className="grid g2">
                <Card title="Capital allocation">
                  <Table head={['Portfolio', 'Target allocation']} rows={alloc.map(([k, v]) => [k, pct(v, 0)])} empty="No allocation." />
                  <h3 style={{ margin: '10px 0 4px' }}>Paper accounts</h3>
                  <Table
                    head={['Portfolio', 'Start', 'Cash', 'Peak equity', 'State']}
                    empty="No paper accounts."
                    rows={accs.map(([k, a]) => [k, money(a.starting_balance), money(a.cash), money(a.peak_equity), a.suspended ? <Badge tone="bad">suspended: {a.suspend_reason}</Badge> : <Badge tone="ok">active</Badge>])}
                  />
                </Card>
                <Card title="Exposure (open notional)">
                  <Table head={['Instrument', 'Signed notional']} empty="No open exposure." rows={exp.map(([k, v]) => [k, money(v)])} />
                </Card>
              </div>
              <div className="grid g2">
                <Card title="Paper equity curve">
                  <EquityChart points={d.paper_equity_curve} baseline={start} />
                </Card>
                <Card title="Monthly performance (paper)">
                  <MonthlyTable monthly={perf.monthly_returns} />
                  <KV rows={[['Average monthly', pct(perf.avg_monthly_return)], ['Since', perf.since ? String(perf.since).slice(0, 10) : DASH]]} />
                </Card>
              </div>
              <div className="grid g2">
                <Card title="Market correlation (daily)">
                  <Heatmap matrix={d.market_correlation ?? {}} />
                </Card>
                <Card title="Strategy correlation (backtest replay)">
                  <Heatmap matrix={bt.correlation ?? {}} />
                  {!bt.correlation && <div className="note">Needs at least two strategies with trades.</div>}
                </Card>
              </div>
              <Card title="Backtest replay" right={<Badge tone="info">{bt.portfolio ?? name}</Badge>}>
                {bt.note && <div className="banner info">{bt.note}</div>}
                {bt.metrics ? (
                  <>
                    <KV
                      rows={[
                        ['Capital', money(bt.capital)],
                        ['Strategies', int(bt.strategies?.length)],
                        ['Exposure overlap', pct(bt.exposure_overlap, 1)],
                        ['Suspended in replay', bool(bt.suspended)],
                      ]}
                    />
                    <h3 style={{ margin: '10px 0 4px' }}>Metrics (incl. drawdowns)</h3>
                    <Metrics m={bt.metrics} />
                    <div className="grid g2" style={{ marginTop: 10 }}>
                      <div>
                        <h3 style={{ marginBottom: 4 }}>Risk concentration</h3>
                        <Table head={['Instrument', 'Share of risk']} empty="No data." rows={Object.entries((bt.risk_concentration ?? {}) as Record<string, number>).map(([k, v]) => [k, pct(v, 1)])} />
                      </div>
                      <div>
                        <h3 style={{ marginBottom: 4 }}>Skipped trades (risk limits)</h3>
                        <Table head={['Reason', 'Count']} empty="None skipped." rows={Object.entries((bt.skipped ?? {}) as Record<string, number>).map(([k, v]) => [k, num(v, 0)])} />
                      </div>
                    </div>
                    <h3 style={{ margin: '10px 0 4px' }}>Replay equity curve</h3>
                    <EquityChart points={bt.equity_curve} baseline={bt.capital} />
                  </>
                ) : (
                  !bt.note && <div className="empty">No backtest replay data yet.</div>
                )}
              </Card>
            </>
          )
        }}
      </Gate>
    </>
  )
}
