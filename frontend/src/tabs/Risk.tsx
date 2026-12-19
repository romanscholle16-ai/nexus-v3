import { useState } from 'react'
import { api, usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Gauge, KV, Table } from '../ui'
import { money, pct, int, str } from '../fmt'

const FRAC = (v: number) => pct(v, 2)
const CNT = (v: number) => String(v)

function Resume({ p, onDone }: { p: Rec; onDone: () => void }) {
  const [conf, setConf] = useState('')
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const need = `RESUME ${p.portfolio}`
  async function go() {
    setBusy(true)
    setErr(null)
    try {
      await api(`/api/paper/${p.portfolio}/resume`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: conf, note }) })
      onDone()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="banner warn" data-testid={`resume-${p.portfolio}`}>
      <b>Portfolio suspended{p.suspend_reason ? `: ${p.suspend_reason}` : ''}.</b> Paper trading stays halted until a human resumes it.
      <div className="form-stack" style={{ marginTop: 8 }}>
        <label>
          Type <span className="mono">{need}</span> to confirm
          <input type="text" value={conf} onChange={(e) => setConf(e.target.value)} />
        </label>
        <label>
          Note (at least 10 characters; recorded in the audit log)
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="row">
          <button className="okb" disabled={busy || conf !== need || note.trim().length < 10} onClick={go}>
            Resume {p.portfolio}
          </button>
          {err && <span className="neg">{err}</span>}
        </div>
      </div>
    </div>
  )
}

function Lower({ limits, ceilings, onSaved }: { limits: Rec; ceilings: Rec; onSaved: () => void }) {
  const keys = Object.keys(ceilings)
  const [key, setKey] = useState(keys[0] ?? '')
  const [val, setVal] = useState('')
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null)
  async function save() {
    setMsg(null)
    const n = Number(val)
    if (val.trim() === '' || !Number.isFinite(n)) return setMsg({ tone: 'bad', text: 'Enter a number' })
    try {
      await api(`/api/settings/risk`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...limits, [key]: n }) })
      setMsg({ tone: 'ok', text: 'Saved' })
      setVal('')
      onSaved()
    } catch (e) {
      setMsg({ tone: 'bad', text: (e as Error).message })
    }
  }
  return (
    <>
      <div className="row">
        <select value={key} onChange={(e) => setKey(e.target.value)} data-testid="risk-key">
          {keys.map((k) => <option key={k} value={k}>{k} (now {String(limits[k])}, ceiling {String(ceilings[k])})</option>)}
        </select>
        <input type="text" placeholder="new value" value={val} onChange={(e) => setVal(e.target.value)} style={{ width: 140 }} data-testid="risk-val" />
        <button className="primary" onClick={save} data-testid="risk-save">Lower limit</button>
        {msg && <Badge tone={msg.tone}>{msg.text}</Badge>}
      </div>
      <div className="note">Limits can only be tightened (set at or below the ceiling). The server enforces this and rejects any increase above the ceiling. Fractions: 0.005 = 0.5%.</div>
    </>
  )
}

export function Risk() {
  const poll = usePoll<Rec>('/api/risk', 10000)
  return (
    <>
      <h2>Risk Management</h2>
      <Gate poll={poll}>
        {(d) => {
          const L: Rec = d.limits ?? {}
          return (
            <>
              <div className="banner info">Live trading: {d.live_trading_enabled ? 'ENABLED' : 'DISABLED'}. Risk limits apply to the simulated paper accounts.</div>
              <div className="grid g2" style={{ marginBottom: 12 }}>
                {((d.portfolios ?? []) as Rec[]).map((p) => (
                  <Card key={p.portfolio} title={`Portfolio: ${p.portfolio}`} right={p.suspended ? <Badge tone="bad">SUSPENDED</Badge> : <Badge tone="ok">active</Badge>}>
                    <KV rows={[['Equity', money(p.equity)], ['Peak equity', money(p.peak_equity)], ['Open positions', int(p.open_positions)]]} />
                    <h3 style={{ margin: '10px 0 6px' }}>Usage vs limit</h3>
                    <Gauge label="Drawdown (suspend at)" value={p.drawdown} limit={L.max_drawdown_suspend} fmt={FRAC} />
                    <Gauge label="Daily loss" value={p.daily_loss} limit={L.max_daily_loss} fmt={FRAC} />
                    <Gauge label="Weekly loss" value={p.weekly_loss} limit={L.max_weekly_loss} fmt={FRAC} />
                    <Gauge label="Open risk" value={p.open_risk} limit={L.max_open_risk} fmt={FRAC} />
                    <Gauge label="Margin utilization" value={p.margin_used} limit={L.max_margin_utilization} fmt={FRAC} />
                    <Gauge label="Open positions" value={p.open_positions} limit={L.max_positions} fmt={CNT} />
                    <h3 style={{ margin: '10px 0 4px' }}>Breaches</h3>
                    {((p.breaches ?? []) as any[]).length === 0 ? (
                      <span className="pos">No breaches</span>
                    ) : (
                      (p.breaches as any[]).map((b, i) => <div key={i} className="banner bad">{typeof b === 'string' ? b : JSON.stringify(b)}</div>)
                    )}
                    {p.suspended && <Resume p={p} onDone={poll.reload} />}
                  </Card>
                ))}
              </div>
              <Card title="Limits and hard ceilings">
                <Table
                  head={['Limit', 'Current', 'Ceiling', 'Headroom to ceiling']}
                  rows={Object.keys(L).map((k) => {
                    const c = d.ceilings?.[k]
                    return [k, str(L[k]), c === undefined ? 'no ceiling' : str(c), c === undefined ? '—' : String(Number((c - L[k]).toPrecision(6)))]
                  })}
                />
                <h3 style={{ margin: '12px 0 6px' }}>Tighten a limit</h3>
                <Lower limits={L} ceilings={d.ceilings ?? {}} onSaved={poll.reload} />
              </Card>
            </>
          )
        }}
      </Gate>
    </>
  )
}
