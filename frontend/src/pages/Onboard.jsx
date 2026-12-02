import { useEffect, useRef, useState } from 'react'
import { useMapEvents } from 'react-leaflet'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { BaseMap, Marker, pinIcon, useMap } from '../components/map'
import { Alert, Err, Spinner } from '../components/ui'

const DRAFT_KEY = 'sitescout.onboard.draft'
const EMPTY = { title: '', rent_monthly: '', deposit_months: '', carpet_sqft: '', frontage_ft: '', floor: '', ceiling_ft: '',
  parking_slots: '', power_kva: '', property_type: '', availability: '', owner_name: '', owner_phone: '', notes: '',
  address: '', locality: '', pincode: '' }

function PinPicker({ pos, setPos }) {
  useMapEvents({ click: (e) => setPos([e.latlng.lat, e.latlng.lng]) })
  const map = useMap()
  useEffect(() => { if (pos) map.setView(pos, Math.max(map.getZoom(), 17)) }, [pos?.[0], pos?.[1]])
  return pos ? <Marker position={pos} icon={pinIcon()} draggable
    eventHandlers={{ dragend: (e) => { const p = e.target.getLatLng(); setPos([p.lat, p.lng]) } }} /> : null
}

async function compress(file, maxDim = 1280, quality = 0.72) {
  const img = await createImageBitmap(file)
  const s = Math.min(1, maxDim / Math.max(img.width, img.height))
  const c = document.createElement('canvas')
  c.width = Math.round(img.width * s); c.height = Math.round(img.height * s)
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height)
  return new Promise((res) => c.toBlob(res, 'image/jpeg', quality))
}

const Chips = ({ value, onChange, options }) => (
  <div className="chips">{options.map(([k, l]) => (
    <button type="button" key={k} className={'chip' + (value === k ? ' on' : '')} onClick={() => onChange(value === k ? '' : k)}>{l}</button>
  ))}</div>
)

export default function Onboard() {
  const [q] = useSearchParams()
  const nav = useNavigate()
  const saved = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null')
  const [f, setF] = useState(saved?.f || EMPTY)
  const [pos, setPos] = useState(saved?.pos || null)
  const [device, setDevice] = useState(null)
  const [gpsBusy, setGpsBusy] = useState(false)
  const [check, setCheck] = useState(null)
  const [photos, setPhotos] = useState([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [dupes, setDupes] = useState(null)
  const taskId = q.get('task')
  const checkTimer = useRef()

  useEffect(() => { localStorage.setItem(DRAFT_KEY, JSON.stringify({ f, pos })) }, [f, pos])
  useEffect(() => {
    if (!pos) return
    clearTimeout(checkTimer.current)
    checkTimer.current = setTimeout(async () => {
      try {
        const c = await api(`/api/properties/check?lat=${pos[0]}&lon=${pos[1]}`)
        setCheck(c)
        if (c.address) setF((x) => ({ ...x, address: x.address || c.address.address || '', locality: x.locality || c.address.locality || '', pincode: x.pincode || c.address.pincode || '' }))
      } catch { setCheck(null) }
    }, 700)
  }, [pos?.[0], pos?.[1]])

  function gps() {
    if (!navigator.geolocation) { setErr(new Error('This device has no GPS / location permission.')); return }
    setGpsBusy(true)
    navigator.geolocation.getCurrentPosition((p) => {
      const d = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }
      setDevice(d); setPos([d.lat, d.lon]); setGpsBusy(false)
    }, (e) => { setErr(new Error('Location failed: ' + e.message + '. Tap the map to drop the pin instead.')); setGpsBusy(false) },
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 10000 })
  }

  const set = (k) => (e) => setF({ ...f, [k]: e?.target ? e.target.value : e })
  const num = (v) => (v === '' || v == null ? null : Number(v))

  async function submit(confirm = false) {
    setErr(null); setBusy(true)
    try {
      const body = {
        title: f.title, lat: pos[0], lon: pos[1], device_lat: device?.lat ?? null, device_lon: device?.lon ?? null,
        gps_accuracy_m: device?.acc ?? null, address: f.address || null, locality: f.locality || null, pincode: f.pincode || null,
        scout_task_id: taskId ? Number(taskId) : null, rent_monthly: num(f.rent_monthly), deposit_months: num(f.deposit_months),
        carpet_sqft: num(f.carpet_sqft), frontage_ft: num(f.frontage_ft), floor: f.floor || null, ceiling_ft: num(f.ceiling_ft),
        parking_slots: num(f.parking_slots), power_kva: num(f.power_kva), property_type: f.property_type || null,
        availability: f.availability || null, owner_name: f.owner_name || null, owner_phone: f.owner_phone || null,
        notes: f.notes || null, confirm_not_duplicate: confirm,
      }
      const p = await api('/api/properties', { method: 'POST', body })
      for (const ph of photos) {
        const fd = new FormData()
        fd.append('file', ph.blob, 'photo.jpg'); fd.append('caption', ph.caption || '')
        await api(`/api/properties/${p.id}/photos`, { method: 'POST', form: fd })
      }
      localStorage.removeItem(DRAFT_KEY)
      nav(`/properties/${p.id}`)
    } catch (e) {
      if (e.status === 409 && e.data?.duplicates) setDupes(e.data.duplicates)
      else setErr(e)
      setBusy(false)
    }
  }

  async function addPhotos(e) {
    const files = [...e.target.files]
    const out = []
    for (const file of files) {
      const blob = await compress(file)
      out.push({ blob, url: URL.createObjectURL(blob), caption: '' })
    }
    setPhotos((p) => [...p, ...out].slice(0, 8))
    e.target.value = ''
  }

  const rentPsf = f.rent_monthly && f.carpet_sqft ? Number(f.rent_monthly) / Number(f.carpet_sqft) : null
  const canSubmit = pos && f.title.length >= 3 && check?.ok !== false && !busy

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); submit(false) }}>
      <h1>Onboard a property</h1>
      {taskId && <Alert kind="info">Linked to scouting task #{taskId}</Alert>}
      {saved && <small className="muted">Draft restored from this device. <button type="button" className="ghost" onClick={() => { setF(EMPTY); setPos(null); localStorage.removeItem(DRAFT_KEY) }}>Start fresh</button></small>}

      <div className="card stack">
        <h2>1 · Location</h2>
        <button type="button" className="big primary" onClick={gps} disabled={gpsBusy}>{gpsBusy ? <Spinner /> : '📍'} Use my current location</button>
        <div className="muted" style={{ fontSize: '.85rem' }}>Then drag the pin onto the property entrance (or tap the map).</div>
        <BaseMap className="map short" center={pos || undefined} zoom={pos ? 17 : 12}>
          <PinPicker pos={pos} setPos={setPos} />
        </BaseMap>
        {device && <small>GPS ±{Math.round(device.acc)} m{device.acc > 50 && ' (weak; double-check the pin)'}</small>}
        {check?.ok === false && <Alert kind="err">{check.error}</Alert>}
        {check?.duplicates?.length > 0 && (
          <Alert kind="warn">Already onboarded nearby: {check.duplicates.map((d) => <span key={d.id}><Link to={`/properties/${d.id}`}>{d.code} {d.title}</Link> ({d.distance_m} m) </span>)}</Alert>
        )}
        {check?.area && <Alert kind="info">Inside analysed area <b>{check.area.name}</b> (fitness {check.area.score}, {check.area.grade})</Alert>}
      </div>

      <div className="card">
        <h2>2 · Property</h2>
        <div className="field"><label>Name / landmark *</label><input required minLength={3} value={f.title} onChange={set('title')} placeholder="e.g. Ground floor, opp. Vijayanagar bus stand" /></div>
        <div className="field"><label>Address</label><textarea rows={2} value={f.address} onChange={set('address')} /></div>
        <div className="grid cols-2">
          <div className="field"><label>Locality</label><input value={f.locality} onChange={set('locality')} /></div>
          <div className="field"><label>Pincode</label><input inputMode="numeric" pattern="\d{6}" value={f.pincode} onChange={set('pincode')} /></div>
        </div>
        <div className="field"><label>Type</label>
          <Chips value={f.property_type} onChange={set('property_type')} options={[['standalone', 'Standalone'], ['complex_unit', 'Unit in complex'], ['mall', 'Mall'], ['residential_conversion', 'Residential conversion']]} /></div>
        <div className="field"><label>Floor</label>
          <Chips value={f.floor} onChange={set('floor')} options={[['ground', 'Ground'], ['ground_plus_first', 'Ground + 1st'], ['first', '1st'], ['basement', 'Basement'], ['other', 'Other']]} /></div>
        <div className="grid cols-2">
          <div className="field"><label>Carpet area (sq ft)</label><input inputMode="numeric" type="number" min="0" value={f.carpet_sqft} onChange={set('carpet_sqft')} /></div>
          <div className="field"><label>Frontage (ft)</label><input inputMode="decimal" type="number" min="0" value={f.frontage_ft} onChange={set('frontage_ft')} /></div>
          <div className="field"><label>Ceiling height (ft)</label><input inputMode="decimal" type="number" min="0" value={f.ceiling_ft} onChange={set('ceiling_ft')} /></div>
          <div className="field"><label>Parking slots</label><input inputMode="numeric" type="number" min="0" value={f.parking_slots} onChange={set('parking_slots')} /></div>
          <div className="field"><label>Power load (kVA)</label><input inputMode="decimal" type="number" min="0" value={f.power_kva} onChange={set('power_kva')} /></div>
        </div>
      </div>

      <div className="card">
        <h2>3 · Commercials</h2>
        <div className="grid cols-2">
          <div className="field"><label>Rent per month (₹)</label><input inputMode="numeric" type="number" min="0" value={f.rent_monthly} onChange={set('rent_monthly')} placeholder="leave blank if unknown" /></div>
          <div className="field"><label>Deposit (months)</label><input inputMode="decimal" type="number" min="0" value={f.deposit_months} onChange={set('deposit_months')} /></div>
        </div>
        {rentPsf && <small>= ₹{rentPsf.toFixed(0)}/sq ft/month {check?.rent_benchmark_mock && <>· <span className="mock">MOCK</span> area benchmark ₹{check.rent_benchmark_mock}</>}
          {(rentPsf < 10 || rentPsf > 600) && <b style={{ color: 'var(--red)' }}> · looks wrong: monthly rent in rupees?</b>}</small>}
        <div className="field" style={{ marginTop: '.6rem' }}><label>Availability</label>
          <Chips value={f.availability} onChange={set('availability')} options={[['immediate', 'Immediate'], ['1_3_months', '1–3 months'], ['3_plus_months', '3+ months']]} /></div>
        <div className="grid cols-2">
          <div className="field"><label>Owner / broker name</label><input value={f.owner_name} onChange={set('owner_name')} /></div>
          <div className="field"><label>Phone</label><input type="tel" value={f.owner_phone} onChange={set('owner_phone')} /></div>
        </div>
        <div className="field"><label>Notes</label><textarea rows={2} value={f.notes} onChange={set('notes')} placeholder="Visibility, neighbours, condition…" /></div>
      </div>

      <div className="card stack">
        <h2>4 · Photos</h2>
        <label className="btn" style={{ justifyContent: 'center', color: 'var(--purple)' }}>
          📷 Add photos<input type="file" accept="image/*" capture="environment" multiple hidden onChange={addPhotos} />
        </label>
        <div className="photos">{photos.map((p, i) => (
          <div key={i} style={{ position: 'relative' }}>
            <img src={p.url} alt="" />
            <button type="button" className="ghost" style={{ position: 'absolute', top: 2, right: 2, background: '#fff', padding: '.1rem .4rem' }}
              onClick={() => setPhotos(photos.filter((_, j) => j !== i))}>✕</button>
          </div>))}
        </div>
        <small className="muted">Front, frontage from across the road, inside, and the street. Photos are compressed on the phone before upload.</small>
      </div>

      <Err e={err} />
      {dupes && (
        <Alert kind="warn">
          <b>Possible duplicate.</b> Already onboarded within 60 m:
          <ul>{dupes.map((d) => <li key={d.id}><Link to={`/properties/${d.id}`}>{d.code} {d.title}</Link>, {d.distance_m} m away ({d.stage})</li>)}</ul>
          <button type="button" onClick={() => submit(true)} disabled={busy}>It's a different unit: submit anyway</button>
        </Alert>
      )}
      <button className="big accent" disabled={!canSubmit}>{busy ? <Spinner /> : '✓'} Submit property</button>
      {!pos && <small className="muted">Set the location first.</small>}
      <small className="muted">Your answers are saved on this phone as you type, so a dropped signal or closed tab won't lose them.</small>
    </form>
  )
}
