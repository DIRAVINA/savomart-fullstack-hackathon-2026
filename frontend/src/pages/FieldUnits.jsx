import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Empty, Err, Spinner, Status } from '../components/ui'
import { cacheUnit, useSync } from '../offline'
import { NetBar } from './FieldUnit'

const LK = 'sitescout.units'

export default function FieldUnits() {
  const sync = useSync()
  const [units, setUnits] = useState(JSON.parse(localStorage.getItem(LK) || 'null'))
  const [err, setErr] = useState(null)
  useEffect(() => {
    api('/api/field/units').then(async (u) => {
      setUnits(u); localStorage.setItem(LK, JSON.stringify(u))
      // pre-download each open unit so it can be opened without signal later
      for (const x of u.filter((x) => x.status !== 'done')) {
        try { cacheUnit(await api(`/api/field/units/${x.id}`)) } catch { /* ignore */ }
      }
    }).catch((e) => { if (!units) setErr(e) })
  }, [])
  return (
    <div className="stack">
      <NetBar sync={sync} />
      <h1>My survey work</h1>
      <Err e={err} />
      {!units && !err && <Spinner />}
      {units?.length === 0 && <Empty>No work units assigned yet.</Empty>}
      {units?.map((u) => (
        <Link key={u.id} to={`/field/units/${u.id}`} className="card" style={{ display: 'block', color: 'inherit', borderLeft: `6px solid ${u.color}` }}>
          <div className="row between"><b>{u.name} · {u.request_title}</b><Status s={u.status} /></div>
          <div className="progress" style={{ margin: '.5rem 0' }}><i style={{ width: (u.lane_count ? 100 * (u.done + u.skipped) / u.lane_count : 0) + '%' }} /></div>
          <small>{u.done + u.skipped}/{u.lane_count} lanes · {(u.length_m / 1000).toFixed(1)} km{u.due_date && ` · due ${u.due_date}`}{u.priority === 'high' && ' · HIGH PRIORITY'}</small>
        </Link>
      ))}
      <small className="muted">Units are saved to this phone when you open this screen, so you can keep working without signal.</small>
    </div>
  )
}
