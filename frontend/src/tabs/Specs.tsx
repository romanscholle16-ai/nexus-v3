import { useState } from 'react'
import { api, usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table, statusTone } from '../ui'
import { dt, str } from '../fmt'

const showVal = (v: unknown) => (v === undefined || v === null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v))

function parseVal(s: string): unknown {
  const t = s.trim()
  try {
    return JSON.parse(t)
  } catch {
    return t
  }
}

function VerifyForm({ instruments, fields, onDone }: { instruments: string[]; fields: string[]; onDone: () => void }) {
  const [sym, setSym] = useState(instruments[0] ?? '')
  const [field, setField] = useState(fields[0] ?? '')
  const [value, setValue] = useState('')
  const [url, setUrl] = useState('')
  const [quote, setQuote] = useState('')
  const [status, setStatus] = useState('VERIFIED')
  const [by, setBy] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [ok, setOk] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function submit() {
    setErr(null)
    setOk(null)
    setBusy(true)
    try {
      const r = await api<Rec>(`/api/specs/${sym}/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ updates: { [field]: { value: parseVal(value), source_url: url.trim(), quote: quote.trim(), status } }, verified_by: by.trim() }),
      })
      setOk(`Recorded new spec version for ${sym}${r?.version ? ` (v${r.version})` : ''}.`)
      onDone()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="form-stack" data-testid="verify-form">
      <label>
        Instrument
        <select value={sym} onChange={(e) => setSym(e.target.value)} data-testid="vf-symbol">
          {instruments.map((s) => <option key={s}>{s}</option>)}
        </select>
      </label>
      <label>
        Field
        <select value={field} onChange={(e) => setField(e.target.value)} data-testid="vf-field">
          {fields.map((s) => <option key={s}>{s}</option>)}
        </select>
      </label>
      <label>
        Value (number, text, or JSON for structured fields)
        <input type="text" value={value} onChange={(e) => setValue(e.target.value)} data-testid="vf-value" />
      </label>
      <label>
        Status
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option>VERIFIED</option>
          <option>NOT_APPLICABLE</option>
        </select>
      </label>
      <label>
        Official source URL (https://www.btcc.com/...)
        <input type="text" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.btcc.com/en-CA/fees" data-testid="vf-url" />
      </label>
      <label>
        Exact quoted text from that page
        <textarea rows={3} value={quote} onChange={(e) => setQuote(e.target.value)} data-testid="vf-quote" />
      </label>
      <label>
        Verified by
        <input type="text" value={by} onChange={(e) => setBy(e.target.value)} data-testid="vf-by" />
      </label>
      <div className="row">
        <button className="primary" disabled={busy || !sym || !field || value.trim() === '' || !url.trim() || !quote.trim() || !by.trim()} onClick={submit} data-testid="vf-submit">
          Submit verification
        </button>
        {err && <span className="neg" data-testid="vf-error">{err}</span>}
        {ok && <span className="pos">{ok}</span>}
      </div>
      <div className="note">The server rejects submissions without an official btcc.com https source and a quote. Each accepted submission appends a new immutable spec version.</div>
    </div>
  )
}

export function Specs() {
  const poll = usePoll<Rec>('/api/specs/admin', 30000)
  return (
    <>
      <h2>BTCC Specifications</h2>
      <Gate poll={poll}>
        {(d) => {
          const insts = (d.instruments ?? []) as Rec[]
          const crit = (d.critical_fields ?? []) as string[]
          const blocked: string[] = insts.filter((i) => !i.verification?.fully_verified).map((i) => i.symbol)
          return (
            <>
              <div className="banner bad" data-testid="spec-blocked">
                <b>Qualification is BLOCKED</b> (final stage 12 and promotion) for any instrument whose critical fields are not VERIFIED against official BTCC sources.
                {blocked.length > 0 ? ` Currently blocked: ${blocked.join(', ')}.` : ' All instruments are fully verified.'} Fields marked VERIFIED cite the exact text of an official BTCC page. The rest (fees, contract size, tick, minimum quantity, leverage, margin tiers, trading hours) are shown only by BTCC's JavaScript fee table or the logged-in trading interface, so a person must copy the exact text from the official page into the form below.
              </div>
              <div className="note" style={{ marginBottom: 8 }}>
                Last monitor check: {dt(d.last_monitor_check?.ts)}; BTCC source reachable: {(d.last_monitor_check?.sources_reachable ?? []).map((x: boolean) => (x ? 'yes' : 'no')).join(' / ') || '—'}. {d.workflow}
              </div>
              {insts.map((i) => {
                const v: Rec = i.verification ?? {}
                return (
                  <Card key={i.symbol} title={`${i.symbol} (${i.portfolio}) - spec v${i.version}`} right={v.fully_verified ? <Badge tone="ok">fully verified</Badge> : <Badge tone="bad">BLOCKED: {(v.unverified ?? []).length} unverified field(s)</Badge>}>
                    <Table
                      head={['Field', 'Status', 'Value', 'Source']}
                      rows={crit.map((f) => {
                        const fd: Rec | undefined = i.fields?.[f]
                        const st: string = v.fields?.[f] ?? fd?.status ?? 'UNVERIFIED'
                        return [
                          f,
                          <Badge tone={fd ? statusTone(st) : 'bad'}>{fd ? st : 'MISSING'}</Badge>,
                          <span className="mono wrap">{fd ? showVal(fd.value) : '—'}{fd?.unit ? ` ${fd.unit}` : ''}</span>,
                          <span className="wrap dim">{fd ? str(fd.source) : 'no data'}</span>,
                        ]
                      })}
                    />
                  </Card>
                )
              })}
              <Card title="Manual verification">
                <VerifyForm instruments={insts.map((i) => i.symbol)} fields={crit} onDone={poll.reload} />
              </Card>
            </>
          )
        }}
      </Gate>
    </>
  )
}
