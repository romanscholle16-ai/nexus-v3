import { useEffect, useState } from 'react'
import { api, usePoll, type Rec } from '../api'
import { Badge, Card, Gate } from '../ui'

const TITLES: Record<string, string> = {
  account: 'Account (starting balance, currency, allocation)',
  objectives: 'Objectives (targets)',
  risk: 'Risk limits (fractions: 0.005 = 0.5%)',
  markets: 'Markets',
  timeframes: 'Timeframes',
  research: 'Research frequency',
  qualification: 'Qualification requirements',
  data_sources: 'Data sources',
  paper: 'Paper trading',
  system: 'System',
}

function NumField({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  const [txt, setTxt] = useState(String(value))
  useEffect(() => {
    if (Number(txt) !== value) setTxt(String(value))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value])
  const bad = txt.trim() === '' || !Number.isFinite(Number(txt))
  return (
    <input
      type="text"
      inputMode="decimal"
      value={txt}
      style={bad ? { borderColor: 'var(--bad)' } : undefined}
      onChange={(e) => {
        setTxt(e.target.value)
        const n = Number(e.target.value)
        if (e.target.value.trim() !== '' && Number.isFinite(n)) onChange(n)
      }}
    />
  )
}

function ListField({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [txt, setTxt] = useState(value.join(', '))
  useEffect(() => {
    if (txt.split(',').map((s) => s.trim()).filter(Boolean).join('|') !== value.join('|')) setTxt(value.join(', '))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value])
  return (
    <input
      type="text"
      value={txt}
      onChange={(e) => {
        setTxt(e.target.value)
        onChange(e.target.value.split(',').map((s) => s.trim()).filter(Boolean))
      }}
    />
  )
}

function Field({ label, value, onChange }: { label: string; value: any; onChange: (v: any) => void }) {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    return (
      <fieldset style={{ gridColumn: '1 / -1', border: '1px solid var(--line)', borderRadius: 3, padding: 8 }}>
        <legend className="dim">{label}</legend>
        <div className="form-grid">
          {Object.entries(value).map(([k, v]) => (
            <Field key={k} label={k} value={v} onChange={(nv) => onChange({ ...value, [k]: nv })} />
          ))}
        </div>
      </fieldset>
    )
  }
  return (
    <div className="field">
      <label>{label}</label>
      {typeof value === 'number' ? (
        <NumField value={value} onChange={onChange} />
      ) : typeof value === 'boolean' ? (
        <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
      ) : Array.isArray(value) ? (
        <>
          <ListField value={value.map(String)} onChange={onChange} />
          <div className="hint">comma-separated</div>
        </>
      ) : (
        <input type="text" value={value ?? ''} onChange={(e) => onChange(e.target.value)} />
      )}
    </div>
  )
}

function KeyForm({ k, server, onSaved }: { k: string; server: any; onSaved: (all: Rec) => void }) {
  const [draft, setDraft] = useState<any>(server)
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const dirty = JSON.stringify(draft) !== JSON.stringify(server)
  // adopt server value when it changes and the user has no pending edits
  const [lastServer, setLastServer] = useState(server)
  if (JSON.stringify(lastServer) !== JSON.stringify(server)) {
    setLastServer(server)
    if (!dirty) setDraft(server)
  }

  const warnings: string[] = []
  if (k === 'account' && draft?.allocation) {
    const sum = Object.values(draft.allocation as Record<string, number>).reduce((a, b) => a + Number(b), 0)
    if (Math.abs(sum - 1) > 1e-6) warnings.push(`Allocation sums to ${(sum * 100).toFixed(1)}% (expected 100%).`)
  }

  async function save() {
    setBusy(true)
    setMsg(null)
    try {
      const all = await api<Rec>(`/api/settings/${k}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft) })
      setMsg({ tone: 'ok', text: 'Saved' })
      onSaved(all)
    } catch (e) {
      setMsg({ tone: 'bad', text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const readonly = k === 'system'
  return (
    <Card
      title={TITLES[k] ?? k}
      right={
        <div className="row" style={{ marginBottom: 0 }}>
          {msg && <Badge tone={msg.tone}>{msg.text}</Badge>}
          {dirty && <Badge tone="warn">unsaved</Badge>}
          <button disabled={!dirty} onClick={() => setDraft(server)}>
            Reset
          </button>
          <button className="primary" disabled={!dirty || busy || readonly} onClick={save} data-testid={`save-${k}`}>
            Save
          </button>
        </div>
      }
    >
      {readonly && <div className="note" style={{ marginBottom: 8 }}>The paused flag is controlled by the Pause/Resume button in the header.</div>}
      {warnings.map((w) => (
        <div className="banner warn" key={w}>
          {w}
        </div>
      ))}
      <div className="form-grid">
        {draft !== null && typeof draft === 'object' && !Array.isArray(draft) ? (
          Object.entries(draft).map(([f, v]) => (
            <Field key={f} label={f} value={v} onChange={(nv) => setDraft({ ...draft, [f]: nv })} />
          ))
        ) : (
          <Field label={k} value={draft} onChange={setDraft} />
        )}
      </div>
    </Card>
  )
}

export function Settings({ onSaved }: { onSaved: () => void }) {
  const poll = usePoll<Rec>('/api/settings', 30000)
  return (
    <>
      <h2>Settings</h2>
      <div className="banner info">Changes apply to future research cycles and simulations. Live trading cannot be enabled from this dashboard.</div>
      <Gate poll={poll}>
        {(s) => (
          <div className="grid g2">
            {Object.keys(s).map((k) => (
              <KeyForm
                key={k}
                k={k}
                server={s[k]}
                onSaved={() => {
                  poll.reload()
                  onSaved()
                }}
              />
            ))}
          </div>
        )}
      </Gate>
    </>
  )
}
