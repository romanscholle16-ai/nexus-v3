import type { Poll, Rec } from '../api'
import { Badge, Card, EquityChart, Gate, KV, Progress, Stat, statusTone } from '../ui'
import { DASH, age, money, pct, signCls, int, num } from '../fmt'
import { MonthlyTable } from '../ui'

export function Overview({ poll }: { poll: Poll<Rec> }) {
  return (
    <>
      <h2>Overview</h2>
      <Gate poll={poll}>{(o) => <Body o={o} />}</Gate>
    </>
  )
}

function Objective({ label, target, value }: { label: string; target: number | null; value: number | null }) {
  const frac = target && value !== null && value !== undefined ? value / target : null
  return (
    <div style={{ marginBottom: 10 }}>
      <div className="row" style={{ marginBottom: 0, justifyContent: 'space-between' }}>
        <span>{label}</span>
        <span className="mono">
          {pct(value)} <span className="dim">of {pct(target, 0)} target</span>
        </span>
      </div>
      <Progress value={frac} tone={frac !== null && frac >= 1 ? 'ok' : 'info'} />
      <div className="note">Progress this month vs target: {frac === null ? DASH : pct(Math.max(0, frac), 1)} (target, not an expectation)</div>
    </div>
  )
}

function Body({ o }: { o: Rec }) {
  const p = o.performance ?? {}
  const obj = o.objectives ?? {}
  const s = o.strategies ?? {}
  const h = o.health ?? {}
  const wk = o.weekly_trade_frequency
  const minWk = obj.min_trades_per_week
  return (
    <>
      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Starting balance" value={money(o.starting_balance)} sub={o.currency} />
        <Stat label="Simulated equity" value={money(p.current_equity)} sub={`since ${p.since ? String(p.since).slice(0, 10) : DASH}`} />
        <Stat label="Total growth" value={pct(p.total_growth)} tone={signCls(p.total_growth)} />
        <Stat label="Current month" value={pct(p.current_month_return)} tone={signCls(p.current_month_return)} />
        <Stat label="Avg monthly" value={pct(p.avg_monthly_return)} tone={signCls(p.avg_monthly_return)} />
        <Stat label="Max drawdown" value={pct(p.max_drawdown)} sub={`current ${pct(p.current_drawdown)}`} />
      </div>

      <div className="grid g2" style={{ marginBottom: 12 }}>
        <Card title="Objectives (targets, not expectations)">
          <Objective label="Primary monthly objective" target={obj.monthly_primary ?? null} value={p.current_month_return ?? null} />
          <Objective label="Stretch monthly objective" target={obj.monthly_stretch ?? null} value={p.current_month_return ?? null} />
          <Objective label="Average monthly return vs primary" target={obj.monthly_primary ?? null} value={p.avg_monthly_return ?? null} />
          <div style={{ marginTop: 6 }}>
            <div className="row" style={{ marginBottom: 0, justifyContent: 'space-between' }}>
              <span>Weekly trade frequency</span>
              <span className="mono">
                {num(wk, 2)} <span className="dim">/ min {num(minWk, 1)} per week</span>
              </span>
            </div>
            <Progress value={wk !== null && wk !== undefined && minWk ? wk / minWk : null} tone={wk >= minWk ? 'ok' : 'warn'} />
            <div className="note">{wk !== null && wk !== undefined && minWk && wk < minWk ? 'Below minimum trade frequency.' : ''}</div>
          </div>
        </Card>
        <Card title="Strategies & research">
          <div className="stats">
            <Stat label="Qualified" value={int(s.qualified)} />
            <Stat label="Paper" value={int(s.paper)} />
            <Stat label="Candidates" value={int(s.candidates)} />
            <Stat label="Rejected" value={int(s.rejected)} />
            <Stat label="Suspended" value={int(s.suspended)} />
            <Stat label="Experiments" value={int(o.experiments)} />
          </div>
          <h3 style={{ margin: '12px 0 6px' }}>Paper performance</h3>
          <KV
            rows={[
              ['Closed trades', int(o.paper?.closed_trades)],
              ['Win rate', o.paper?.win_rate == null ? 'no data yet' : pct(o.paper.win_rate, 1)],
              ['Net P&L', money(o.paper?.net_pnl)],
            ]}
          />
        </Card>
      </div>

      <div className="grid g2">
        <Card title="Simulated equity curve" right={<span className="dim">simulated, not real funds</span>}>
          <EquityChart points={o.equity_curve} baseline={o.starting_balance} />
        </Card>
        <div>
          <Card title="System health" right={<Badge tone={statusTone(h.status ?? '')}>{h.status ?? DASH}</Badge>}>
            <KV
              rows={[
                ['Worker', h.worker_running ? 'running' : 'stopped'],
                ['Supervisor', h.supervisor_running ? 'running' : 'stopped'],
                ['Worker heartbeat age', age(h.worker_heartbeat_age_s)],
                ['Market feed age', age(h.market_feed_age_s)],
              ]}
            />
          </Card>
          <Card title="Monthly returns">
            <MonthlyTable monthly={p.monthly_returns} />
          </Card>
        </div>
      </div>
      <div className="banner info" data-testid="disclaimer">
        {o.disclaimer ?? DASH}
      </div>
    </>
  )
}
