import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, KV } from '../ui'
import { DASH, pct, str } from '../fmt'
import { PaperResults, PositionsTable, QuoteBlock, SignalsTable, StrategyTable, TfChips, Verification } from './MarketPanel'

const NAMES: Record<string, string> = { US500: 'S&P 500 (US500)', NAS100: 'Nasdaq 100 (NAS100)' }

export function Indices() {
  const poll = usePoll<Rec>('/api/markets/index', 20000)
  return (
    <>
      <h2>Stocks / Indices</h2>
      <Gate poll={poll}>
        {(d) => {
          const sess = d.session ?? null
          const insts = d.instruments as Rec[]
          const productUnverified = insts.some((i) => i.spec?.verification?.fields?.product_type === 'UNVERIFIED')
          const noBidAsk = insts.some((i) => i.quote && (i.quote.bid == null || i.quote.ask == null))
          return (
            <>
              {productUnverified && <div className="banner warn">Warning: the BTCC product type for these index instruments is UNVERIFIED. Results are simulations on a proxy cash-index feed.</div>}
              {noBidAsk && <div className="banner warn">Warning: no live bid/ask is available for index products (delayed last-price proxy only), so real-time spread cannot be assessed and honest paper trading is limited.</div>}
              <Card title="Session status">
                {sess ? (
                  <div className="row" style={{ marginBottom: 0 }}>
                    <span className="mono">NY time: {str(sess.new_york_time)}</span>
                    <Badge tone={sess.cash_session_open ? 'ok' : 'warn'}>US cash session {sess.cash_session_open ? 'OPEN' : 'CLOSED'}</Badge>
                    <span className="dim">{sess.note}</span>
                  </div>
                ) : (
                  <div className="empty">No session data.</div>
                )}
              </Card>
              <div className="grid g2">
                {insts.map((i) => {
                  const f = i.spec?.financing
                  return (
                    <Card key={i.instrument} title={NAMES[i.instrument] ?? i.instrument} right={<Badge tone={i.quote ? 'info' : 'dim'}>{i.quote?.regime || 'regime —'}</Badge>}>
                      <h3>Market status</h3>
                      <QuoteBlock q={i.quote} />
                      <h3 style={{ marginTop: 12 }}>Overnight financing (spec)</h3>
                      {f ? (
                        <KV
                          rows={[
                            ['Long annual rate', pct(f.annual_rate_long)],
                            ['Short annual rate', pct(f.annual_rate_short)],
                            ['Day count', str(f.day_count)],
                            ['Rollover', str(f.rollover_time)],
                            ['Triple day', str(f.triple_day)],
                          ]}
                        />
                      ) : (
                        <div className="empty">No financing parameters ({DASH}).</div>
                      )}
                      <h3 style={{ marginTop: 12 }}>Strategy performance</h3>
                      <StrategyTable rows={i.strategies} />
                      <PaperResults i={i} />
                      <h3 style={{ marginTop: 12 }}>Timeframes tested</h3>
                      <TfChips by={i.experiments_by_timeframe} />
                      <h3 style={{ marginTop: 12 }}>Active signals</h3>
                      <SignalsTable rows={i.recent_signals} />
                      <h3 style={{ marginTop: 12 }}>Open paper positions</h3>
                      <PositionsTable rows={i.open_positions} />
                      <h3 style={{ marginTop: 12 }}>Spec verification</h3>
                      <Verification spec={i.spec} />
                    </Card>
                  )
                })}
              </div>
            </>
          )
        }}
      </Gate>
    </>
  )
}
