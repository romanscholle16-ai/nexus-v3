import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, KV, Table } from '../ui'
import { dt, int, money, num, price, signCls, str } from '../fmt'

export function Paper() {
  const poll = usePoll<Rec>('/api/paper?limit=200', 15000)
  return (
    <>
      <h2>Paper Trading</h2>
      <div className="banner info">All fills below are SIMULATED. No real orders are placed on any exchange or broker; live trading is disabled.</div>
      <Gate poll={poll}>
        {(d) => {
          const pos = (d.positions ?? []) as Rec[]
          const open = pos.filter((p) => p.is_open)
          const closed = pos.filter((p) => !p.is_open)
          return (
            <>
              <div className="grid g2" style={{ marginBottom: 12 }}>
                {((d.accounts ?? []) as Rec[]).length === 0 && <Card title="Accounts"><div className="empty">No paper accounts yet.</div></Card>}
                {((d.accounts ?? []) as Rec[]).map((a) => (
                  <Card key={a.portfolio} title={`Account: ${a.portfolio}`} right={a.suspended ? <Badge tone="bad">SUSPENDED</Badge> : <Badge tone="ok">active</Badge>}>
                    <KV rows={[['Starting balance', money(a.starting_balance)], ['Cash', money(a.cash)], ['Peak equity', money(a.peak_equity)], ['Suspend reason', str(a.suspend_reason)]]} />
                    <div className="note">Simulated account. Cash excludes unrealised P&amp;L of open positions.</div>
                  </Card>
                ))}
              </div>
              <Card title={`Open positions (${open.length})`} right={<Badge tone="warn">SIMULATED</Badge>}>
                <Table
                  head={['ID', 'Strat', 'Instrument', 'Side', 'Qty', 'Entry', 'Stop', 'TP', 'Risk', 'Margin', 'Fees', 'Carry', 'Opened']}
                  empty="No open paper positions."
                  rows={open.map((p) => [int(p.id), int(p.strategy_id), p.instrument, p.side > 0 ? 'long' : 'short', num(p.qty, 4), price(p.entry_price), price(p.stop_price), price(p.take_profit), money(p.risk_amount), money(p.margin), money(p.fees_paid), money(p.carry_paid), dt(p.opened_at)])}
                />
              </Card>
              <Card title={`Closed positions (${closed.length})`} right={<Badge tone="warn">SIMULATED</Badge>}>
                <Table
                  head={['ID', 'Strat', 'Instrument', 'Side', 'Qty', 'Entry', 'Exit', 'Net P&L', 'Fees', 'Opened', 'Closed']}
                  empty="No closed paper trades yet."
                  rows={closed.map((p) => [int(p.id), int(p.strategy_id), p.instrument, p.side > 0 ? 'long' : 'short', num(p.qty, 4), price(p.entry_price), price(p.exit_price), <span className={signCls(p.pnl_net)}>{money(p.pnl_net)}</span>, money(p.fees_paid), dt(p.opened_at), dt(p.closed_at)])}
                />
              </Card>
              <Card title="Orders / fills" right={<Badge tone="warn">ALL FILLS SIMULATED</Badge>}>
                <Table
                  head={['ID', 'Strat', 'Instrument', 'Side', 'Type', 'Intent', 'Qty', 'Expected', 'Fill', 'Bid', 'Ask', 'Fee', 'Status', 'Reason', 'Fill type', 'Created']}
                  empty="No paper orders yet."
                  rows={((d.orders ?? []) as Rec[]).map((o) => [int(o.id), int(o.strategy_id), o.instrument, o.side > 0 ? 'buy' : 'sell', str(o.order_type), str(o.intent), num(o.qty, 4), price(o.expected_price), price(o.fill_price), price(o.bid), price(o.ask), money(o.fee), <Badge tone={o.status === 'filled' ? 'ok' : 'warn'}>{o.status}</Badge>, <span className="wrap">{str(o.reason)}</span>, <Badge tone="warn">SIMULATED</Badge>, dt(o.created_at)])}
                />
              </Card>
            </>
          )
        }}
      </Gate>
    </>
  )
}
