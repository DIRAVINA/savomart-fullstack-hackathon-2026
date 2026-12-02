import { Circle } from 'react-leaflet'
import { Link } from 'react-router-dom'
import { api, fmt, useApi } from '../api'
import { BaseMap, FitTo } from '../components/map'
import { Empty, Err, Spinner, Status } from '../components/ui'

export default function ExecTasks() {
  const { data, error, reload } = useApi('/api/scout-tasks')
  if (error) return <Err e={error} />
  if (!data) return <Spinner />
  const open = data.filter((t) => ['open', 'in_progress'].includes(t.status))
  const setStatus = async (t, status) => { await api(`/api/scout-tasks/${t.id}`, { method: 'PATCH', body: { status } }); reload() }
  return (
    <div className="stack">
      <h1>Where to scout</h1>
      {open.length > 0 && (
        <BaseMap className="map short">
          {open.map((t) => <Circle key={t.id} center={[t.center.lat, t.center.lon]} radius={t.radius_m} pathOptions={{ color: '#782B90' }} />)}
          <FitTo points={open.map((t) => [t.center.lat, t.center.lon])} deps={[open.length]} maxZoom={15} />
        </BaseMap>
      )}
      {!data.length && <Empty>No scouting tasks yet. Your manager will send them here.</Empty>}
      {data.map((t) => (
        <div key={t.id} className="card stack">
          <div className="row between"><b>{t.title}</b><Status s={t.status} /></div>
          {t.brief && <div style={{ fontSize: '.92rem' }}>{t.brief}</div>}
          <div className="muted" style={{ fontSize: '.82rem' }}>
            Within {t.radius_m} m · {t.properties} onboarded · assigned {fmt.ago(t.created_at)}{t.due_date && ` · due ${t.due_date}`}
          </div>
          {['open', 'in_progress'].includes(t.status) && (
            <div className="row">
              <a className="btn" target="_blank" rel="noreferrer" href={`https://www.google.com/maps/dir/?api=1&destination=${t.center.lat},${t.center.lon}`}>🧭 Navigate</a>
              <Link className="btn primary" to={`/exec/onboard?task=${t.id}`}>+ Onboard property</Link>
              <button className="ghost right" onClick={() => setStatus(t, 'done')}>Mark done</button>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
