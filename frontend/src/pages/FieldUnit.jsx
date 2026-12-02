import { useEffect, useMemo, useState } from 'react'
import { CircleMarker, Polyline, Tooltip } from 'react-leaflet'
import { useParams } from 'react-router-dom'
import { api, fmt, uuid } from '../api'
import { useUser } from '../App'
import { BaseMap, FitTo } from '../components/map'
import { Alert, Err, Spinner } from '../components/ui'
import { cacheUnit, cachedUnit, clearDraft, enqueue, flush, getQueue, loadDraft, saveDraft, useSync } from '../offline'

export function NetBar({ sync }) {
  if (!sync.online) return <div className="netbar off">📴 Offline: captures are saved on this phone{sync.pending ? ` (${sync.pending} waiting to sync)` : ''}</div>
  if (sync.pending) return <div className="netbar pend" onClick={flush}>⏳ {sync.pending} capture(s) syncing… tap to retry</div>
  return null
}

const Chips = ({ value, onChange, options }) => (
  <div className="chips">{options.map(([k, l]) => (
    <button type="button" key={k} className={'chip' + (String(value) === String(k) ? ' on' : '')} onClick={() => onChange(String(value) === String(k) ? '' : k)}>{l}</button>
  ))}</div>
)

function Stepper({ value, onChange, step = 1 }) {
  const v = value === '' || value == null ? '' : Number(value)
  return (
    <div className="stepper">
      <button type="button" onClick={() => onChange(Math.max(0, (v || 0) - step))}>−</button>
      <input inputMode="numeric" type="number" min="0" value={v} onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))} />
      <button type="button" onClick={() => onChange((v || 0) + step)}>+</button>
    </div>
  )
}

const BLANK = { households: '', building_mix: '', apartment_units: '', affluence: '', kirana_count: '', organised_store_name: '',
  footfall: '', lane_condition: '', vehicle_access: '', under_construction: false, notes: '' }

function LaneSheet({ lane, onClose, onSaved }) {
  const prev = lane.survey?.data
  const [d, setD] = useState(() => loadDraft(lane.id) || { ...BLANK, ...(prev || {}) })
  const [skip, setSkip] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => { saveDraft(lane.id, d) }, [d])
  const set = (k) => (v) => setD((x) => ({ ...x, [k]: v?.target ? (v.target.type === 'checkbox' ? v.target.checked : v.target.value) : v }))

  function save(status) {
    if (status === 'done' && (d.households === '' || d.households == null)) { setErr('Enter the approximate number of households (doors / flats).'); return }
    const data = status === 'done' ? d : { skip_reason: skip, notes: d.notes }
    enqueue({ client_id: uuid(), lane_id: lane.id, status, data, captured_at: new Date().toISOString() })
    clearDraft(lane.id)
    onSaved(lane.id, status)
  }

  return (
    <>
      <div className="backdrop" onClick={onClose} />
      <div className="sheet">
        <div className="row between"><h2 style={{ margin: 0 }}>{lane.name || 'Unnamed lane'}</h2><button className="ghost" onClick={onClose}>✕</button></div>
        <small>{lane.highway} · {lane.length_m} m{lane.survey && ` · last captured ${fmt.ago(lane.survey.captured_at)}`}</small>
        <div style={{ marginTop: '.8rem' }}>
          <div className="field"><label>Households on this lane (doors + flats) *</label><Stepper value={d.households} onChange={set('households')} step={5} /></div>
          <div className="field"><label>Mostly…</label><Chips value={d.building_mix} onChange={set('building_mix')}
            options={[['independent', 'Independent houses'], ['apartments', 'Apartments'], ['mixed', 'Mixed'], ['commercial', 'Commercial'], ['vacant', 'Vacant plots']]} /></div>
          {['apartments', 'mixed'].includes(d.building_mix) && <div className="field"><label>Apartment units (approx.)</label><Stepper value={d.apartment_units} onChange={set('apartment_units')} step={10} /></div>}
          <div className="field"><label>Affluence: 1 = mostly bicycles, 3 = two-wheelers + some cars, 5 = cars, ACs, gated</label>
            <Chips value={d.affluence} onChange={set('affluence')} options={[[1, '1'], [2, '2'], [3, '3'], [4, '4'], [5, '5']]} /></div>
          <div className="field"><label>Kirana / grocery shops on the lane</label><Stepper value={d.kirana_count} onChange={set('kirana_count')} /></div>
          <div className="field"><label>Organised store seen? (name)</label><input value={d.organised_store_name || ''} onChange={set('organised_store_name')} placeholder="e.g. Reliance Smart, More" /></div>
          <div className="field"><label>Footfall right now</label><Chips value={d.footfall} onChange={set('footfall')} options={[['low', 'Low'], ['medium', 'Medium'], ['high', 'High']]} /></div>
          <div className="field"><label>Lane condition</label><Chips value={d.lane_condition} onChange={set('lane_condition')} options={[['good', 'Good'], ['narrow', 'Narrow'], ['unpaved', 'Unpaved'], ['flood_prone', 'Flood-prone']]} /></div>
          <div className="field"><label>Vehicle access</label><Chips value={d.vehicle_access} onChange={set('vehicle_access')} options={[['car', 'Car'], ['two_wheeler', '2-wheeler only'], ['walk_only', 'Walk only']]} /></div>
          <label className="row" style={{ color: 'var(--ink)' }}><input type="checkbox" style={{ width: 'auto' }} checked={!!d.under_construction} onChange={set('under_construction')} /> New construction on this lane</label>
          <div className="field"><label>Notes</label><textarea rows={2} value={d.notes || ''} onChange={set('notes')} /></div>
          {err && <Alert kind="err">{err}</Alert>}
          <button className="big primary" onClick={() => save('done')}>✓ Save lane</button>
          <details style={{ marginTop: '.8rem' }}>
            <summary className="muted">Can't survey this lane?</summary>
            <div style={{ marginTop: '.5rem' }}>
              <Chips value={skip} onChange={setSkip} options={[['no_access', 'No access / gated'], ['not_found', "Lane doesn't exist"], ['unsafe', 'Unsafe'], ['other', 'Other']]} />
              <button className="big" style={{ marginTop: '.5rem' }} disabled={!skip} onClick={() => save('skipped')}>Skip lane</button>
            </div>
          </details>
          <small className="muted">Autosaved on this phone as you type.</small>
        </div>
      </div>
    </>
  )
}

export default function FieldUnit() {
  const { id } = useParams()
  const user = useUser()
  const sync = useSync()
  const [unit, setUnit] = useState(cachedUnit(id))
  const [err, setErr] = useState(null)
  const [open, setOpen] = useState(null)
  const [me, setMe] = useState(null)
  const [local, setLocal] = useState({})
  const readOnly = user.role !== 'survey_exec'

  const load = () => api(`/api/field/units/${id}`).then((u) => { setUnit(u); cacheUnit(u); setErr(null) })
    .catch((e) => { if (!cachedUnit(id)) setErr(e) })
  useEffect(() => { load() }, [id])
  useEffect(() => { if (sync.online && sync.pending === 0) load() }, [sync.pending])
  useEffect(() => {
    if (!navigator.geolocation) return
    const w = navigator.geolocation.watchPosition((p) => setMe([p.coords.latitude, p.coords.longitude]), () => {}, { enableHighAccuracy: true })
    return () => navigator.geolocation.clearWatch(w)
  }, [])

  const queued = useMemo(() => Object.fromEntries(getQueue().map((q) => [q.lane_id, q.status])), [sync.pending, local])
  if (err) return <Err e={err} />
  if (!unit) return <Spinner />
  const status = (l) => local[l.id] || queued[l.id] || l.status
  const lanes = [...unit.lanes].sort((a, b) => (status(a) === 'pending' ? 0 : 1) - (status(b) === 'pending' ? 0 : 1) || (a.name || '~').localeCompare(b.name || '~'))
  const doneN = unit.lanes.filter((l) => status(l) !== 'pending').length
  const color = (l) => (status(l) === 'done' ? '#2f9e44' : status(l) === 'skipped' ? '#868e96' : unit.color)

  return (
    <div className="stack">
      <NetBar sync={sync} />
      <div>
        <h1 style={{ marginBottom: 0 }}>{unit.name} · {unit.request_title}</h1>
        <small>{doneN}/{unit.lanes.length} lanes{unit.cached_at && !sync.online && ` · offline copy from ${fmt.ago(unit.cached_at)}`}</small>
        <div className="progress" style={{ marginTop: '.4rem' }}><i style={{ width: (100 * doneN / Math.max(1, unit.lanes.length)) + '%' }} /></div>
      </div>
      {unit.notes && <Alert kind="info">{unit.notes}</Alert>}
      {sync.rejected.length > 0 && <Alert kind="warn">{sync.rejected.length} capture(s) were rejected by the server: {sync.rejected.slice(-1)[0].error}</Alert>}
      <BaseMap className="map" style={{ height: 300 }}>
        {unit.lanes.map((l) => (
          <Polyline key={l.id} positions={l.coords} pathOptions={{ color: color(l), weight: 6, opacity: 0.85 }}
            eventHandlers={readOnly ? undefined : { click: () => setOpen(l) }}><Tooltip>{l.name || 'Unnamed lane'}</Tooltip></Polyline>
        ))}
        {me && <CircleMarker center={me} radius={7} pathOptions={{ color: '#fff', fillColor: '#3b5bdb', fillOpacity: 1, weight: 2 }} />}
        <FitTo points={unit.lanes.flatMap((l) => l.coords)} deps={[unit.id]} />
      </BaseMap>
      <div>
        {lanes.map((l) => (
          <div key={l.id} className="list-item" onClick={() => !readOnly && setOpen(l)} style={{ cursor: readOnly ? 'default' : 'pointer' }}>
            <span style={{ width: 10, height: 10, borderRadius: 5, background: color(l), flex: 'none' }} />
            <div style={{ flex: 1 }}><b>{l.name || 'Unnamed lane'}</b> <small>{l.length_m} m</small>
              {l.survey?.data?.households != null && <div className="muted" style={{ fontSize: '.8rem' }}>{l.survey.data.households} households · affluence {l.survey.data.affluence ?? '—'}</div>}</div>
            <small>{queued[l.id] ? '⏳ waiting to sync' : status(l)}</small>
          </div>
        ))}
      </div>
      {open && <LaneSheet lane={open} onClose={() => setOpen(null)} onSaved={(lid, st) => { setLocal((x) => ({ ...x, [lid]: st })); setOpen(null) }} />}
    </div>
  )
}
