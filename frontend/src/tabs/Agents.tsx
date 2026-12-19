import { usePoll, type Rec } from '../api'
import { Badge, Card, Gate, Table, statusTone } from '../ui'
import { age, ageOfTs, dt, int, str } from '../fmt'

const brief = (d: unknown) => {
  const s = d === undefined || d === null ? '' : JSON.stringify(d)
  return s.length > 140 ? s.slice(0, 140) + '…' : s
}

export function Agents() {
  const poll = usePoll<Rec>('/api/agents', 15000)
  return (
    <>
      <h2>Agent Activity</h2>
      <Gate poll={poll}>
        {(d) => (
          <>
            <div className="banner info">{d.note ?? 'Services are deterministic local processes.'} (No AI runs after deployment.)</div>
            <Card title="Services">
              <Table
                head={['Service', 'Role', 'Last activity (UTC)', 'Ago', 'Last event', 'Tasks']}
                empty="No services."
                rows={((d.services ?? []) as Rec[]).map((s) => [
                  s.name,
                  <span className="wrap">{s.role}</span>,
                  dt(s.last_activity?.ts),
                  s.last_activity ? age(ageOfTs(s.last_activity.ts)) : 'never',
                  s.last_activity ? (
                    <span className="wrap">
                      <b>{s.last_activity.event}</b> <span className="mono dim">{brief(s.last_activity.details)}</span>
                    </span>
                  ) : (
                    'no activity recorded'
                  ),
                  Object.keys(s.tasks ?? {}).length === 0 ? 'none' : Object.entries(s.tasks).map(([k, v]) => <Badge key={k} tone={statusTone(k)}>{k}: {String(v)}</Badge>),
                ])}
              />
            </Card>
            <Card title="Recent task queue">
              <Table
                head={['ID', 'Agent', 'Type', 'Status', 'Attempts', 'Error', 'Created', 'Updated']}
                empty="Task queue is empty."
                rows={((d.tasks ?? []) as Rec[]).map((t) => [str(t.id), str(t.agent ?? t.service ?? t.name), str(t.kind ?? t.type), <Badge tone={statusTone(t.status)}>{str(t.status)}</Badge>, int(t.attempts), <span className="neg wrap">{str(t.error)}</span>, dt(t.created_at), dt(t.updated_at ?? t.finished_at)])}
              />
            </Card>
            <Card title="Activity feed">
              <Table
                head={['Time (UTC)', 'Actor', 'Event', 'Details']}
                empty="No activity yet."
                rows={((d.activity ?? []) as Rec[]).map((a) => [dt(a.ts), a.actor, a.event, <span className="mono dim wrap">{brief(a.details)}</span>])}
              />
            </Card>
          </>
        )}
      </Gate>
    </>
  )
}
