import { useState } from 'react'
import { api, useApiDown, usePoll, type Rec } from './api'
import { Badge, statusTone } from './ui'
import { Overview } from './tabs/Overview'
import { Crypto } from './tabs/Crypto'
import { Indices } from './tabs/Indices'
import { Lab } from './tabs/Lab'
import { Monitor } from './tabs/Monitor'
import { Portfolio } from './tabs/Portfolio'
import { Health } from './tabs/Health'
import { Settings } from './tabs/Settings'
import { dt } from './fmt'

const TABS = [
  ['overview', 'Overview'],
  ['crypto', 'Crypto'],
  ['indices', 'Stocks/Indices'],
  ['lab', 'Strategy Lab'],
  ['monitor', 'Market Monitor'],
  ['portfolio', 'Portfolio'],
  ['health', 'System Health'],
  ['settings', 'Settings'],
] as const
type TabId = (typeof TABS)[number][0]

export default function App() {
  const initial = (location.hash.slice(1) as TabId) || 'overview'
  const [tab, setTab] = useState<TabId>(TABS.some((t) => t[0] === initial) ? initial : 'overview')
  const ov = usePoll<Rec>('/api/overview', 15000)
  const down = useApiDown()
  const [busy, setBusy] = useState(false)
  const [ctlErr, setCtlErr] = useState<string | null>(null)

  const paused: boolean | null = ov.data ? !!ov.data.paused : null
  const live: boolean | null = ov.data ? !!ov.data.live_trading_enabled : null
  const status: string | undefined = ov.data?.health?.status

  async function toggle() {
    if (paused === null) return
    setBusy(true)
    setCtlErr(null)
    try {
      await api(`/api/control/${paused ? 'resume' : 'pause'}`, { method: 'POST' })
      ov.reload()
    } catch (e) {
      setCtlErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const go = (t: TabId) => {
    setTab(t)
    history.replaceState(null, '', '#' + t)
  }

  return (
    <>
      {(down || (ov.error && ov.data === null)) && <div className="banner bad sticky" role="alert">API unreachable - data shown may be stale or missing</div>}
      <div className="topbar">
        <span className="brand">NEXUS V3</span>
        {live === null ? (
          <Badge tone="dim">LIVE TRADING: —</Badge>
        ) : live ? (
          <span className="badge bad big">LIVE TRADING: ENABLED</span>
        ) : (
          <span className="badge big live-off" data-testid="live-badge">LIVE TRADING: DISABLED</span>
        )}
        <Badge tone={status ? statusTone(status) : 'dim'}>health: {status ?? '—'}</Badge>
        <Badge tone={paused ? 'warn' : paused === false ? 'ok' : 'dim'} title="Master pause state">
          {paused === null ? 'state: —' : paused ? 'PAUSED' : 'RUNNING'}
        </Badge>
        <span className="spacer" />
        <span className="dim mono" style={{ fontSize: 11 }}>updated {ov.updated ? dt(ov.updated.toISOString()) + ' UTC' : '—'}</span>
        <button className={paused ? 'okb' : 'warnb'} disabled={busy || paused === null} onClick={toggle} data-testid="pause-btn">
          {paused ? 'Resume' : 'Pause'}
        </button>
        {ctlErr && <span className="neg">{ctlErr}</span>}
      </div>
      <nav className="tabs">
        {TABS.map(([id, label]) => (
          <button key={id} className={'tab' + (tab === id ? ' active' : '')} onClick={() => go(id)}>
            {label}
          </button>
        ))}
      </nav>
      <main>
        {tab === 'overview' && <Overview poll={ov} />}
        {tab === 'crypto' && <Crypto />}
        {tab === 'indices' && <Indices />}
        {tab === 'lab' && <Lab />}
        {tab === 'monitor' && <Monitor />}
        {tab === 'portfolio' && <Portfolio />}
        {tab === 'health' && <Health />}
        {tab === 'settings' && <Settings onSaved={ov.reload} />}
      </main>
    </>
  )
}
