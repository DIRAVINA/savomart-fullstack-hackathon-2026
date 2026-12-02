import { Link } from 'react-router-dom'
import { fmt, useApi } from '../api'
import { useUser } from '../App'
import { Empty, Err, Spinner, Status } from '../components/ui'

export default function SurveyRequests() {
  const user = useUser()
  const { data, error } = useApi('/api/catchments', { pollMs: 5000, pollWhile: (d) => d.some((r) => r.status === 'preparing') })
  if (error) return <Err e={error} />
  if (!data) return <Spinner />
  const groups = [
    ['Needs planning', (r) => ['requested', 'preparing', 'failed'].includes(r.status)],
    ['In the field', (r) => ['planned', 'in_progress'].includes(r.status)],
    ['Done', (r) => ['completed', 'reused', 'cancelled'].includes(r.status)],
  ]
  return (
    <div className="stack">
      <h1>{user.role === 'survey_manager' ? 'Catchment study requests' : 'Catchment studies'}</h1>
      {!data.length && <Empty>No catchment studies yet. BD managers request them from a property or an area report.</Empty>}
      {groups.map(([title, fn]) => {
        const rows = data.filter(fn)
        if (!rows.length) return null
        return (
          <div key={title} className="card">
            <h2>{title} <span className="muted">({rows.length})</span></h2>
            {rows.map((r) => (
              <Link key={r.id} to={`/catchments/${r.id}`} className="list-item" style={{ color: 'inherit' }}>
                <div style={{ flex: 1 }}>
                  <b>#{r.id} {r.title}</b> {r.priority === 'high' && <span className="badge red">high priority</span>}
                  <div className="muted" style={{ fontSize: '.82rem' }}>
                    by {r.requested_by} · {fmt.ago(r.created_at)}
                    {r.reuse_info?.coverage > 0 && ` · ${Math.round(r.reuse_info.coverage * 100)}% reusable from earlier studies`}
                    {r.households_estimated && ` · ~${fmt.num(r.households_estimated)} households`}
                  </div>
                </div>
                {r.progress.total > 0 && <div style={{ width: 120 }}><div className="progress"><i style={{ width: r.progress.pct + '%' }} /></div><small>{r.progress.done + r.progress.skipped}/{r.progress.total} lanes</small></div>}
                <Status s={r.status} />
              </Link>
            ))}
          </div>
        )
      })}
    </div>
  )
}
