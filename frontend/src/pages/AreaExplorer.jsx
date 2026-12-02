import { polygonToCells } from 'h3-js'
import { useState } from 'react'
import { useMapEvents } from 'react-leaflet'
import { Link, useNavigate } from 'react-router-dom'
import { api, fmt, useApi } from '../api'
import { BaseMap, FitTo, Hex, StoreMarkers } from '../components/map'
import { Alert, Err, Grade, Score, Spinner, Status } from '../components/ui'

const RES = 8
const MAX_CELLS = 60

function GridLayer({ selected, toggle }) {
  const [cells, setCells] = useState([])
  const [zoom, setZoom] = useState(11)
  const map = useMapEvents({
    moveend: () => update(),
    zoomend: () => update(),
  })
  function update() {
    const z = map.getZoom()
    setZoom(z)
    if (z < 13) { setCells([]); return }
    const b = map.getBounds()
    const poly = [[b.getSouth(), b.getWest()], [b.getSouth(), b.getEast()], [b.getNorth(), b.getEast()], [b.getNorth(), b.getWest()]]
    const cs = polygonToCells(poly, RES)
    setCells(cs.length > 2500 ? [] : cs)
  }
  return (
    <>
      {cells.filter((c) => !selected.has(c)).map((c) => (
        <Hex key={c} cell={c} color="#782B90" fill={0.03} weight={0.6} onClick={toggle} />
      ))}
      {zoom < 13 && <ZoomHint />}
    </>
  )
}

function ZoomHint() {
  return (
    <div className="leaflet-top leaflet-right" style={{ pointerEvents: 'none' }}>
      <div className="leaflet-control alert info" style={{ margin: 10 }}>Zoom in to see the selection grid</div>
    </div>
  )
}

export default function AreaExplorer() {
  const nav = useNavigate()
  const [mode, setMode] = useState('locality')
  const [value, setValue] = useState('')
  const [name, setName] = useState('')
  const [selected, setSelected] = useState(new Set())
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [compare, setCompare] = useState(new Set())
  const reports = useApi('/api/areas', { pollMs: 4000, pollWhile: (d) => d.some((r) => ['queued', 'running'].includes(r.status)) })
  const stores = useApi('/api/stores')

  const toggle = (c) => {
    if (mode !== 'cells') { setMode('cells'); setPreview(null) }
    setSelected((s) => {
      const n = new Set(s)
      if (n.has(c)) n.delete(c)
      else if (n.size < MAX_CELLS) n.add(c)
      return n
    })
  }

  async function doPreview() {
    setErr(null); setBusy(true)
    try {
      const r = await api(`/api/geo/resolve?type=${mode}&value=${encodeURIComponent(value)}`)
      setPreview(r); setSelected(new Set(r.cells)); if (!name) setName(r.label)
    } catch (e) { setErr(e) } finally { setBusy(false) }
  }

  async function run() {
    setErr(null); setBusy(true)
    try {
      const body = mode === 'cells' || preview
        ? { name: name || undefined, selection_type: 'cells', selection_value: preview ? `${mode}: ${value}` : name || null, cells: [...selected] }
        : { name: name || undefined, selection_type: mode, selection_value: value }
      const r = await api('/api/areas', { method: 'POST', body })
      nav(`/areas/${r.id}`)
    } catch (e) { setErr(e); setBusy(false) }
  }

  const sel = [...selected]
  return (
    <div className="split">
      <div className="stack">
        <div className="card stack">
          <h2>Analyse an area</h2>
          <div className="chips">
            {[['locality', 'Locality'], ['pincode', 'Pincode'], ['cells', 'Pick grid cells']].map(([k, l]) => (
              <button key={k} className={'chip' + (mode === k ? ' on' : '')} onClick={() => { setMode(k); setPreview(null); if (k !== 'cells') setSelected(new Set()) }}>{l}</button>
            ))}
          </div>
          {mode !== 'cells' ? (
            <form className="row" onSubmit={(e) => { e.preventDefault(); doPreview() }}>
              <input placeholder={mode === 'pincode' ? 'e.g. 600042' : 'e.g. Velachery, Anna Nagar, Tambaram'} value={value}
                onChange={(e) => setValue(e.target.value)} inputMode={mode === 'pincode' ? 'numeric' : 'text'} style={{ flex: 1 }} />
              <button disabled={busy || !value}>Find</button>
            </form>
          ) : (
            <div className="muted">Zoom in and click hexagons (~0.74 km² each) to select up to {MAX_CELLS}. Click again to remove.</div>
          )}
          {preview && <Alert kind="info">{preview.label}: {preview.cells.length} cells. Boundary from: {preview.method}. Adjust by clicking cells.</Alert>}
          <div className="field"><label>Report name</label><input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Velachery east" /></div>
          <Err e={err} />
          <div className="row between">
            <span className="muted">{sel.length} cells · ~{(sel.length * 0.74).toFixed(1)} km²</span>
            <div className="row">
              {sel.length > 0 && <button className="ghost" onClick={() => { setSelected(new Set()); setPreview(null) }}>Clear</button>}
              <button className="primary" disabled={busy || !sel.length} onClick={run}>{busy ? <Spinner /> : '▶'} Run virtual analysis</button>
            </div>
          </div>
        </div>

        <div className="card">
          <div className="row between">
            <h2>Saved reports</h2>
            {compare.size >= 2 && <Link className="btn primary" to={`/areas/compare?ids=${[...compare].join(',')}`}>Compare {compare.size}</Link>}
          </div>
          <Err e={reports.error} />
          {reports.data?.length === 0 && <div className="muted">No reports yet.</div>}
          {reports.data?.map((r) => (
            <div key={r.id} className="list-item">
              <input type="checkbox" style={{ width: 'auto' }} disabled={r.status !== 'done'} checked={compare.has(r.id)} title="Select to compare"
                onChange={() => setCompare((s) => { const n = new Set(s); n.has(r.id) ? n.delete(r.id) : n.size < 4 && n.add(r.id); return n })} />
              <Link to={`/areas/${r.id}`} style={{ flex: 1, color: 'inherit' }}>
                <b>{r.name}</b>
                <div className="muted" style={{ fontSize: '.8rem' }}>{fmt.date(r.completed_at || r.created_at)} · {r.cells.length} cells</div>
              </Link>
              {r.status === 'done' ? <><Grade g={r.grade} /><Score v={r.score} sm /></> : <Status s={r.status} />}
            </div>
          ))}
        </div>
      </div>

      <BaseMap className="map tall">
        <GridLayer selected={selected} toggle={toggle} />
        {sel.map((c) => <Hex key={c} cell={c} color="#782B90" fill={0.45} weight={1.5} onClick={toggle} />)}
        {preview && <FitTo cells={preview.cells} deps={[preview]} />}
        <StoreMarkers stores={stores.data?.stores} />
      </BaseMap>
    </div>
  )
}
