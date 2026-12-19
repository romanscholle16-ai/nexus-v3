import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table, statusTone } from '../ui'
import { dt, int, num, str, DASH } from '../fmt'

const TFS = ['1m', '3m', '5m', '15m', '30m', '1h', '4h', '12h', '1d']

export function DataHealth() {
  const poll = usePoll<Rec>('/api/data/health', 30000)
  const ds = usePoll<Rec>('/api/data/datasets', 60000)
  return (
    <>
      <h2>Data Health</h2>
      <Gate poll={poll}>
        {(d) => {
          const items = (d.datasets ?? []) as Rec[]
          const insts = Array.from(new Set(items.map((x) => x.instrument)))
          const tfs = Array.from(new Set([...TFS, ...items.map((x) => x.timeframe)])).filter((t) => items.some((x) => x.timeframe === t))
          const get = (i: string, t: string) => items.find((x) => x.instrument === i && x.timeframe === t)
          return (
            <>
              <div className="row">
                {Object.entries(d.summary ?? {}).map(([k, v]) => (
                  <Badge key={k} tone={statusTone(k)}>
                    {k}: {String(v)}
                  </Badge>
                ))}
              </div>
              <Card title="Dataset grid (instrument x timeframe)">
                {insts.length === 0 ? (
                  <div className="empty">No datasets.</div>
                ) : (
                  <div className="tbl-wrap">
                    <table className="dgrid" data-testid="data-grid">
                      <thead>
                        <tr>
                          <th />
                          {tfs.map((t) => <th key={t}>{t}</th>)}
                        </tr>
                      </thead>
                      <tbody>
                        {insts.map((i) => (
                          <tr key={i}>
                            <th>{i}</th>
                            {tfs.map((t) => {
                              const x = get(i, t)
                              if (!x) return <td key={t} className="dim">{DASH}</td>
                              const tip = x.status === 'MISSING' ? x.detail : `rows ${x.rows}, age ${num(x.age_hours, 1)}h, validation ${x.validation}, gaps ${x.gaps}, ${x.source} v${x.version}`
                              return (
                                <td key={t} className={'s-' + x.status} title={tip}>
                                  {x.status}
                                </td>
                              )
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <div className="note">MISSING = no clean dataset (source has no history for this resolution or not yet ingested). Hover a cell for details.</div>
              </Card>
              <Card title="Data sources">
                <Table
                  head={['Host', 'Status', 'OK', 'Fail', 'Consecutive failures', 'Latency ms', 'Last OK', 'Last failure', 'Last error']}
                  empty="No source data yet."
                  rows={((d.sources ?? []) as Rec[]).map((s) => [s.host, <Badge tone={statusTone(s.status)}>{s.status}</Badge>, int(s.ok), int(s.fail), int(s.consecutive_failures), num(s.latency_ms, 0), dt(s.last_ok), dt(s.last_failure), str(s.last_error)])}
                />
              </Card>
              <Card title="Datasets needing attention">
                <Table
                  head={['Instrument', 'TF', 'Status', 'Detail']}
                  empty="All datasets OK."
                  rows={items.filter((x) => x.status !== 'OK').map((x) => [x.instrument, x.timeframe, <Badge tone={statusTone(x.status)}>{x.status}</Badge>, <span className="wrap">{str(x.detail ?? x.validation)}</span>])}
                />
              </Card>
            </>
          )
        }}
      </Gate>
      <Card title="Data provenance (latest clean datasets)">
        <Gate poll={ds}>
          {(d) => (
            <Table
              head={['Instrument', 'Res', 'Source', 'Type', 'Rows', 'Range', 'Ver', 'Validation', 'SHA256', 'Retrieved']}
              empty="No datasets yet."
              rows={(d.items as Rec[]).map((x) => [x.instrument, x.resolution, x.source, x.data_type, int(x.rows), `${String(x.start).slice(0, 10)} → ${String(x.end).slice(0, 10)}`, `v${x.version}`, <Badge tone={statusTone(x.validation_status)}>{x.validation_status}</Badge>, <span className="mono">{String(x.sha256 ?? '').slice(0, 10) || DASH}</span>, dt(x.retrieved_at)])}
            />
          )}
        </Gate>
      </Card>
    </>
  )
}
