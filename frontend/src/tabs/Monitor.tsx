import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate } from '../ui'
import { age, dt, num, pct, price, str, DASH } from '../fmt'
import { SignalsTable, ageClass } from './MarketPanel'

export function Monitor() {
  const poll = usePoll<Rec>('/api/market-monitor', 15000)
  return (
    <>
      <h2>Live Market Monitor</h2>
      <Gate poll={poll}>
        {(d) => {
          const qs = d.quotes as Rec[]
          return (
            <>
              <Card title="Quotes" right={<span className="dim">rows highlighted when data age &gt; 2 min (amber) / 15 min (red)</span>}>
                {!qs.length ? (
                  <div className="empty">No quotes yet.</div>
                ) : (
                  <div className="tbl-wrap">
                    <table className="tbl">
                      <thead>
                        <tr>
                          {['Instrument', 'Last', 'Bid', 'Ask', 'Spread bps', 'Volatility', 'Funding', 'Regime', 'Source', 'Data age', 'Timestamp (UTC)'].map((h) => (
                            <th key={h}>{h}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {qs.map((q) => (
                          <tr key={q.instrument} className={ageClass(q.age_seconds)}>
                            <td>{q.instrument}</td>
                            <td className="mono">{price(q.last)}</td>
                            <td className="mono">{price(q.bid)}</td>
                            <td className="mono">{price(q.ask)}</td>
                            <td className="mono">{num(q.spread_bps, 3)}</td>
                            <td className="mono">{q.volatility == null ? DASH : pct(q.volatility, 3)}</td>
                            <td className="mono">{q.funding_rate == null ? DASH : pct(q.funding_rate, 4)}</td>
                            <td>{str(q.regime)}</td>
                            <td>{q.source}</td>
                            <td className="mono">
                              {age(q.age_seconds)} {q.age_seconds > 120 && <Badge tone={q.age_seconds > 900 ? 'bad' : 'warn'}>stale</Badge>}
                            </td>
                            <td className="mono">{dt(q.ts)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
              <div className="grid g2">
                <Card title="Active signals">
                  <SignalsTable rows={d.active_signals} />
                </Card>
                <Card title="Index session">
                  {d.index_session ? (
                    <>
                      <div className="row">
                        <span className="mono">NY {str(d.index_session.new_york_time)}</span>
                        <Badge tone={d.index_session.cash_session_open ? 'ok' : 'warn'}>{d.index_session.cash_session_open ? 'OPEN' : 'CLOSED'}</Badge>
                      </div>
                      <div className="note">{d.index_session.note}</div>
                    </>
                  ) : (
                    <div className="empty">No session data.</div>
                  )}
                </Card>
              </div>
            </>
          )
        }}
      </Gate>
    </>
  )
}
