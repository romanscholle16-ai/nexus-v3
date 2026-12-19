import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, KV, Table, statusTone } from '../ui'
import { age, ageOfTs, bool, dt, int, num, str, DASH } from '../fmt'

function SystemTop() {
  const sy = usePoll<Rec>('/api/system', 10000)
  return (
    <Gate poll={sy}>
      {(s) => {
        const procs = Object.entries((s.processes ?? {}) as Rec)
        const res: Rec = s.resources ?? {}
        const pct1 = (v: unknown) => (v == null ? DASH : `${num(v, 1)}%`)
        return (
          <>
            {s.paused_flag && <div className="banner warn">System is PAUSED (master flag).</div>}
            <div className="grid g2">
              <Card title="Processes and scheduler" right={<Badge tone={s.scheduler?.ok ? 'ok' : 'bad'}>scheduler {s.scheduler?.ok ? 'ok' : 'NOT ok'}</Badge>}>
                <Table head={['Process', 'PID', 'State']} rows={procs.map(([n, p]: [string, any]) => [n, str(p.pid), <Badge tone={p.alive ? 'ok' : 'bad'}>{p.alive ? 'alive' : 'down'}</Badge>])} />
                <KV rows={[['Scheduler heartbeat age', age(s.scheduler?.heartbeat_age_s)], ['API port', str(s.port)], ['Snapshot time (UTC)', dt(s.time)]]} />
              </Card>
              <Card title="Resources">
                <KV rows={[['CPU', pct1(res.cpu_pct)], ['Memory', pct1(res.mem_pct)], ['Memory available', res.mem_avail_mb == null ? DASH : `${int(res.mem_avail_mb)} MB`], ['Disk free', res.disk_free_gb == null ? DASH : `${num(res.disk_free_gb, 1)} GB`]]} />
              </Card>
            </div>
            <div className="grid g2">
              <Card title="Last successes">
                <Table
                  head={['Task', 'Last success (UTC)', 'Ago']}
                  rows={Object.entries((s.last_success ?? {}) as Rec).map(([k, v]) => [k, v ? dt(v) : 'never', v ? age(ageOfTs(v)) : DASH])}
                />
                <KV rows={[['Last experiment', s.last_experiment ? `#${s.last_experiment.id} at ${dt(s.last_experiment.at)}` : 'none yet']]} />
              </Card>
              <Card title="Active jobs and queue">
                <Table head={['Job', 'Started', 'PID']} empty="No active jobs." rows={((s.active_jobs ?? []) as Rec[]).map((j) => [str(j.name), dt(j.started_at), str(j.pid)])} />
                <h3 style={{ margin: '10px 0 4px' }}>Queue</h3>
                {Object.keys(s.queue ?? {}).length === 0 ? <span className="empty">Queue is empty.</span> : <div className="row">{Object.entries(s.queue as Rec).map(([k, v]) => <Badge key={k} tone="info">{k}: {String(v)}</Badge>)}</div>}
              </Card>
            </div>
            <div className="grid g2">
              <Card title="Recent errors">
                <Table head={['Time', 'Error']} empty="No recent errors." rows={((s.recent_errors ?? []) as any[]).map((e) => (typeof e === 'string' ? ['—', <span className="neg wrap">{e}</span>] : [dt(e.ts ?? e.time), <span className="neg wrap">{str(e.error ?? e.message ?? JSON.stringify(e))}</span>]))} />
              </Card>
              <Card title="Failed jobs">
                <Table head={['Job', 'Finished', 'Error']} empty="No failed jobs." rows={((s.failed_jobs ?? []) as Rec[]).map((j) => [str(j.name), dt(j.finished_at), <span className="neg wrap">{str(j.error)}</span>])} />
              </Card>
            </div>
          </>
        )
      }}
    </Gate>
  )
}

export function Health() {
  const h = usePoll<Rec>('/api/health', 15000)
  const au = usePoll<Rec[]>('/api/audit?limit=100', 20000)
  return (
    <>
      <h2>System Health</h2>
      <SystemTop />
      <h3 style={{ marginTop: 18 }}>Worker detail and audit</h3>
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
