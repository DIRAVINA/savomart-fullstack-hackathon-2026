import { useState } from 'react'
import { Circle, Popup, useMapEvents } from 'react-leaflet'
import { Link } from 'react-router-dom'
import { api, fmt, useApi } from '../api'
import { BaseMap, FitTo, Marker, pinIcon } from '../components/map'
import { Alert, Err, Status } from '../components/ui'

function Clicker({ onPick }) {
  useMapEvents({ click: (e) => onPick([e.latlng.lat, e.latlng.lng]) })
  return null
}

export default function ScoutTasks() {
  const tasks = useApi('/api/scout-tasks')
  const users = useApi('/api/users')
  const [draft, setDraft] = useState(null)
  const [msg, setMsg] = useState(null)
  const execs = users.data?.filter((u) => u.role === 'bd_exec') || []

  async function create(e) {
    e.preventDefault()
    try {
      await api('/api/scout-tasks', { method: 'POST', body: { title: draft.title, lat: draft.pos[0], lon: draft.pos[1],
        radius_m: Number(draft.radius_m), brief: draft.brief, assigned_to: Number(draft.assigned_to), due_date: draft.due_date || null } })
      setDraft(null); setMsg('Task sent.'); tasks.reload()
    } catch (e2) { setMsg(null); setDraft({ ...draft, err: e2 }) }
  }
  async function cancel(t) { await api(`/api/scout-tasks/${t.id}`, { method: 'PATCH', body: { status: 'cancelled' } }); tasks.reload() }

  const pts = (tasks.data || []).filter((t) => t.center).map((t) => [t.center.lat, t.center.lon])
  return (
    <div className="split">
      <div className="stack">
        <div className="card">
          <h2>Scouting tasks</h2>
          <div className="muted" style={{ fontSize: '.88rem' }}>Create them from an area report's hotspots, or click anywhere on the map.</div>
          {msg && <Alert kind="ok">{msg}</Alert>}
          <Err e={tasks.error} />
        </div>
        {draft && (
          <form className="card stack" onSubmit={create}>
            <h3>New task at {draft.pos[0].toFixed(4)}, {draft.pos[1].toFixed(4)}</h3>
            <input required placeholder="Title, e.g. Ground-floor units on 100 Ft Road" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            <textarea rows={2} placeholder="Brief for the executive" value={draft.brief} onChange={(e) => setDraft({ ...draft, brief: e.target.value })} />
            <div className="grid cols-2">
              <select required value={draft.assigned_to} onChange={(e) => setDraft({ ...draft, assigned_to: e.target.value })}>
                <option value="">Assign to…</option>{execs.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
              </select>
              <select value={draft.radius_m} onChange={(e) => setDraft({ ...draft, radius_m: e.target.value })}>
                {[300, 500, 800, 1200].map((m) => <option key={m} value={m}>{m} m radius</option>)}
              </select>
            </div>
            <Err e={draft.err} />
            <div className="row"><button type="button" onClick={() => setDraft(null)}>Cancel</button><button className="primary right">Send</button></div>
          </form>
        )}
        {(tasks.data || []).map((t) => (
          <div key={t.id} className="list-item">
            <div style={{ flex: 1 }}>
              <b>{t.title}</b>
              <div className="muted" style={{ fontSize: '.82rem' }}>
                {t.assignee} · {fmt.ago(t.created_at)} · {t.properties} propert{t.properties === 1 ? 'y' : 'ies'} found
                {t.report_id && <> · <Link to={`/areas/${t.report_id}`}>report #{t.report_id}</Link></>}
              </div>
            </div>
            <Status s={t.status} />
            {['open', 'in_progress'].includes(t.status) && <button className="ghost danger" onClick={() => cancel(t)}>✕</button>}
          </div>
        ))}
      </div>
      <BaseMap className="map tall">
        <Clicker onPick={(pos) => setDraft({ pos, title: '', brief: '', assigned_to: '', radius_m: 500 })} />
        {(tasks.data || []).filter((t) => t.center && t.status !== 'cancelled').map((t) => (
          <Circle key={t.id} center={[t.center.lat, t.center.lon]} radius={t.radius_m}
            pathOptions={{ color: t.status === 'done' ? '#2f9e44' : '#782B90', fillOpacity: 0.12 }}>
            <Popup><b>{t.title}</b><br />{t.assignee} · {t.status}</Popup>
          </Circle>
        ))}
        {draft && <Marker position={draft.pos} icon={pinIcon('#d98e04')} />}
        {pts.length > 0 && <FitTo points={pts} deps={[tasks.data?.length]} maxZoom={14} />}
      </BaseMap>
    </div>
  )
}
