import { Link } from 'react-router-dom'
import { useEffect } from 'react'
import { api, fmt, ROLE_LABEL, useApi } from '../api'
import { useUser } from '../App'
import { Err, Spinner } from '../components/ui'

const COUNT_META = {
  properties_to_review: ['New properties to review', '/pipeline'],
  reports_running: ['Area analyses running', '/areas'],
  catchments_open: ['Open catchment studies', '/catchments'],
  open_scout_tasks: ['Open scouting tasks', '/exec/tasks'],
  my_properties: ['Properties I onboarded', '/exec/properties'],
  requests_to_plan: ['Requests waiting to be split', '/catchments'],
  units_unassigned: ['Work units not assigned', '/catchments'],
  my_open_units: ['My open work units', '/field'],
}

const JOB = {
  bd_manager: 'Explore areas, direct scouts, decide which properties move forward and request catchment studies.',
  bd_exec: 'Scout where you are sent and onboard properties from the field.',
  survey_manager: 'Split catchment requests into fair work units, assign them and track progress.',
  survey_exec: 'Walk your assigned lanes and capture ground data, even offline.',
}

const START = {
  bd_manager: [['/areas', 'Analyse an area'], ['/pipeline', 'Review properties']],
  bd_exec: [['/exec/onboard', 'Onboard a property'], ['/exec/tasks', 'My scouting tasks']],
  survey_manager: [['/catchments', 'Open requests']],
  survey_exec: [['/field', 'Start surveying']],
}

export default function Home({ onRead }) {
  const user = useUser()
  const { data, error, loading } = useApi('/api/inbox', {}, [user.id])
  useEffect(() => { if (data?.unread) api('/api/inbox/read', { method: 'POST' }).then(onRead).catch(() => {}) }, [data])
  return (
    <div className="stack">
      <div className="card" style={{ background: 'linear-gradient(120deg, var(--purple), #9b4bb4)', color: '#fff', border: 0 }}>
        <h1>Hi {user.name.split(' ')[0]} 👋</h1>
        <div style={{ opacity: .9 }}><span className="badge yellow">{ROLE_LABEL[user.role]}</span> {JOB[user.role]}</div>
        <div className="row" style={{ marginTop: '.75rem' }}>
          {START[user.role].map(([to, l]) => <Link key={to} to={to} className="btn accent">{l} →</Link>)}
        </div>
      </div>
      <Err e={error} />
      {loading && <Spinner />}
      {data && (
        <>
          <div className="kpis">
            {Object.entries(data.counts).map(([k, v]) => (
              <Link key={k} to={COUNT_META[k]?.[1] || '/'} className="kpi" style={{ background: 'var(--purple-50)', borderRadius: 10, padding: '.7rem', color: 'inherit' }}>
                <b>{v}</b><span className="muted">{COUNT_META[k]?.[0] || k}</span>
              </Link>
            ))}
          </div>
          <div className="card">
            <h2>What needs your attention</h2>
            {!data.activity.length && <div className="muted">Nothing yet. Activity from your team shows up here.</div>}
            {data.activity.map((a) => (
              <Link key={a.id} to={a.link || '/'} className="list-item" style={{ color: 'inherit' }}>
                {!a.read && <span className="badge yellow">new</span>}
                <div style={{ flex: 1 }}>{a.message}</div>
                <small>{fmt.ago(a.at)}</small>
              </Link>
            ))}
          </div>
        </>
      )}
      <div className="muted" style={{ fontSize: '.85rem' }}>
        Demo tip: switch persona with the menu at the top right to walk the full loop (BD Manager → BD Executive → Survey Manager → Survey Executive).
      </div>
    </div>
  )
}
