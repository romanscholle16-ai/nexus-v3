import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, KV, Table, statusTone } from '../ui'
import { age, ageOfTs, bool, dt, int, num, str, DASH } from '../fmt'

export function Health() {
  const h = usePoll<Rec>('/api/health', 15000)
  const ds = usePoll<Rec>('/api/data/datasets', 30000)
  const au = usePoll<Rec[]>('/api/audit?limit=100', 20000)
  return (
    <>
      <h2>System Health</h2>
      <Gate poll={h}>
        {(d) => {
          const sys = d.system ?? {}
          return (
            <>
              <div className="grid g2">
                <Card title="Status" right={<Badge tone={statusTone(d.status)}>{d.status}</Badge>}>
                  <KV
                    rows={[
                      ['Database', d.database_ok ? 'ok' : 'FAILED'],
                      ['Worker running', bool(d.worker_running)],
                      ['Supervisor running', bool(d.supervisor_running)],
                      ['Worker heartbeat age', age(d.worker_heartbeat_age_s)],
                      ['Market feed age', age(d.market_feed_age_s)],
                      ['Research queue (candidates)', int(d.research_queue_candidates)],
                      ['Rejected experiments', int(d.rejected_experiments)],
                      ['Last research cycle', d.last_research_cycle ? `${dt(d.last_research_cycle)} (${age(ageOfTs(d.last_research_cycle))} ago)` : 'never'],
                      ['Last data refresh', d.last_data_refresh ? `${dt(d.last_data_refresh)} (${age(ageOfTs(d.last_data_refresh))} ago)` : 'never'],
                      ['Last backup', d.last_backup ? `${dt(d.last_backup)} (${age(ageOfTs(d.last_backup))} ago)` : 'never'],
                    ]}
                  />
                  <div className="note">{d.agents_note}</div>
                </Card>
                <Card title="Resources">
                  <KV rows={[['CPU', sys.cpu_percent == null ? DASH : `${num(sys.cpu_percent, 1)}%`], ['Memory', sys.memory_percent == null ? DASH : `${num(sys.memory_percent, 1)}%`], ['Disk free', sys.disk_free_gb == null ? DASH : `${num(sys.disk_free_gb, 1)} GB`]]} />
                  <h3 style={{ margin: '10px 0 4px' }}>Processes</h3>
                  <Table
                    head={['Name', 'PID', 'State', 'CPU %', 'RSS MB', 'Started']}
                    rows={(d.processes as Rec[]).map((p) => [p.name, str(p.pid), <Badge tone={p.running === false ? 'bad' : 'ok'}>{p.running === false ? 'stopped' : 'running'}</Badge>, p.cpu_percent == null ? DASH : num(p.cpu_percent, 1), p.rss_mb == null ? DASH : num(p.rss_mb, 1), dt(p.started)])}
                  />
                </Card>
              </div>
              <div className="grid g2">
                <Card title="Running jobs">
                  <Table head={['Job', 'Started', 'PID']} empty="No running jobs." rows={(d.running_jobs as Rec[]).map((j) => [j.name, dt(j.started_at), str(j.pid)])} />
                  <h3 style={{ margin: '10px 0 4px' }}>Job counts</h3>
                  <Table head={['Job', 'Status', 'Count']} empty="No jobs have run yet." rows={(d.job_counts as [string, string, number][]).map(([a, b, c]) => [a, <Badge tone={statusTone(b)}>{b}</Badge>, int(c)])} />
                </Card>
                <Card title="Failed jobs">
                  <Table
                    head={['Job', 'Status', 'Finished', 'Error']}
                    empty="No failed jobs."
                    rows={(d.recent_failed_jobs as Rec[]).map((j) => [j.name, <Badge tone="bad">{j.status}</Badge>, dt(j.finished_at), <span className="neg" style={{ whiteSpace: 'pre-wrap' }}>{j.error}</span>])}
                  />
                </Card>
              </div>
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
      <Card title="Audit log (latest 100)">
        <Gate poll={au}>
          {(rows) => (
            <Table head={['Time (UTC)', 'Actor', 'Event', 'Details']} empty="Audit log is empty." rows={rows.map((r) => [dt(r.ts), r.actor, r.event, <span className="mono dim">{JSON.stringify(r.details)}</span>])} />
          )}
        </Gate>
      </Card>
    </>
  )
}
