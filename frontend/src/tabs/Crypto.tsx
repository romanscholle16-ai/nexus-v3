import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate } from '../ui'
import { PaperResults, PositionsTable, QuoteBlock, SignalsTable, StrategyTable, TfChips, Verification } from './MarketPanel'

export function Crypto() {
  const poll = usePoll<Rec>('/api/markets/crypto', 20000)
  return (
    <>
      <h2>Crypto Markets</h2>
      <Gate poll={poll}>
        {(d) => (
          <div className="grid g2">
            {(d.instruments as Rec[]).map((i) => (
              <Card key={i.instrument} title={i.instrument} right={<Badge tone="info">{i.quote?.regime || 'regime —'}</Badge>}>
                <h3>Quote</h3>
                <QuoteBlock q={i.quote} />
                <h3 style={{ marginTop: 12 }}>Best strategies</h3>
                <StrategyTable rows={i.strategies} />
                <h3 style={{ marginTop: 12 }}>Experiments by timeframe</h3>
                <TfChips by={i.experiments_by_timeframe} />
                <h3 style={{ marginTop: 12 }}>Open paper positions</h3>
                <PositionsTable rows={i.open_positions} />
                <h3 style={{ marginTop: 12 }}>Recent signals</h3>
                <SignalsTable rows={i.recent_signals} />
                <h3 style={{ marginTop: 12 }}>Paper results</h3>
                <PaperResults i={i} />
                <h3 style={{ marginTop: 12 }}>Spec verification</h3>
                <Verification spec={i.spec} />
              </Card>
            ))}
          </div>
        )}
      </Gate>
    </>
  )
}
