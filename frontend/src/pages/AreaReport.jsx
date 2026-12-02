import { useState } from 'react'
import { Popup, Tooltip } from 'react-leaflet'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmt, useApi } from '../api'
import { useUser } from '../App'
import { BaseMap, dotIcon, FitTo, Hex, Marker, numberIcon, ramp, StoreMarkers } from '../components/map'
import { Alert, Breakdown, Err, Grade, Narrative, Score, Sources, Spinner } from '../components/ui'

const STAGES = ['Downloading OpenStreetMap shops, amenities & roads', 'Counting building footprints', 'Loading Savomart store network',
  'Measuring the area (PostGIS)', 'Scoring & finding scouting hotspots', 'Writing the summary']

export default function AreaReport() {
  const { id } = useParams()
  const user = useUser()
  const nav = useNavigate()
  const { data: r, error, reload } = useApi(`/api/areas/${id}`, { pollMs: 2500, pollWhile: (d) => ['queued', 'running'].includes(d.status) }, [id])
  const [task, setTask] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [layers, setLayers] = useState({ heat: true, comp: true, stores: true })

  if (error) return <Err e={error} />
  if (!r) return <Spinner />

  const isMgr = user.role === 'bd_manager'
  async function act(fn) {
    setBusy(true); setMsg(null)
    try { await fn() } catch (e) { setMsg({ kind: 'err', text: e.message }) } finally { setBusy(false) }
  }

  if (r.status !== 'done') {
    const idx = STAGES.indexOf(r.stage)
    return (
      <div className="split">
        <div className="card stack">
          <h1>{r.name}</h1>
          <div className="muted">Started {fmt.date(r.created_at)}</div>
          {r.status === 'failed' ? (
            <>
              <Alert kind="err">{r.error}</Alert>
              <div className="muted">Everything downloaded before the failure is cached, so a retry resumes quickly.</div>
              {isMgr && <button className="primary" disabled={busy} onClick={() => act(async () => { await api(`/api/areas/${id}/retry`, { method: 'POST' }); reload() })}>Retry analysis</button>}
            </>
          ) : (
            <>
              <div className="progress"><i style={{ width: (r.progress || 3) + '%' }} /></div>
              <ul className="steps">
                {STAGES.map((s, i) => <li key={s} className={i < idx ? 'done' : i === idx ? 'now' : ''}>{s}</li>)}
              </ul>
              <div className="muted" style={{ fontSize: '.85rem' }}>
                Public OSM servers can take 20–90 s for a large area. You can leave this page; the report is saved and you'll get a notification.
              </div>
              {isMgr && r.status === 'queued' && Date.now() - new Date(r.created_at).getTime() > 180000 && (
                <button disabled={busy} onClick={() => act(async () => { await api(`/api/areas/${id}/retry`, { method: 'POST' }); reload() })}>Stuck in the queue? Start it now</button>
              )}
            </>
          )}
        </div>
        <BaseMap className="map">
          {r.cells.map((c) => <Hex key={c} cell={c} fill={0.3} />)}
          <FitTo cells={r.cells} deps={[r.id]} />
        </BaseMap>
      </div>
    )
  }

  const f = r.features
  const c = f.counts
  return (
    <div className="stack">
      <div className="card">
        <div className="row">
          <Score v={r.score} />
          <div style={{ flex: 1 }}>
            <h1 style={{ marginBottom: '.2rem' }}>{r.name} <Grade g={r.grade} /></h1>
            <div className="muted">
              Analysed {fmt.date(r.completed_at)} · {f.area_km2} km² · {r.cells.length} grid cells
              {r.rerun_of && <> · re-run of <Link to={`/areas/${r.rerun_of}`}>#{r.rerun_of}</Link></>}
            </div>
          </div>
          {isMgr && (
            <div className="row noprint">
              <button onClick={() => act(async () => { const n = await api(`/api/areas/${id}/rerun`, { method: 'POST' }); nav(`/areas/${n.id}`) })} disabled={busy}>↻ Re-run (new timestamped report)</button>
              <button onClick={() => act(async () => {
                const cr = await api('/api/catchments', { method: 'POST', body: { target_type: 'area', report_id: r.id } })
                nav(`/catchments/${cr.id}`)
              })} disabled={busy}>Request catchment study</button>
              <button onClick={() => window.print()}>Print / PDF</button>
            </div>
          )}
        </div>
        {msg && <div style={{ marginTop: '.5rem' }}><Alert kind={msg.kind}>{msg.text}</Alert></div>}
      </div>

      <div className="split-r">
        <div className="stack">
          <div className="card" style={{ padding: 0 }}>
            <div className="row noprint" style={{ padding: '.5rem .75rem' }}>
              {[['heat', 'Hotspot heatmap'], ['comp', 'Competitors'], ['stores', 'Savomart stores']].map(([k, l]) => (
                <label key={k} className="row" style={{ margin: 0, color: 'var(--ink)' }}>
                  <input type="checkbox" style={{ width: 'auto' }} checked={layers[k]} onChange={() => setLayers((s) => ({ ...s, [k]: !s[k] }))} />{l}
                </label>
              ))}
              <div className="legend right">
                <span><i style={{ background: '#c92a2a' }} />organised</span><span><i style={{ background: '#868e96' }} />kirana</span>
                <span><i style={{ background: '#FFF200', border: '1px solid #782B90' }} />Savomart</span>
              </div>
            </div>
            <BaseMap className="map" style={{ height: 560 }}>
              {layers.heat
                ? Object.entries(r.cell_scores).map(([cell, v]) => <Hex key={cell} cell={cell} color={ramp(v)} fill={0.55} weight={0.2}><Tooltip>Cell score {v}</Tooltip></Hex>)
                : r.cells.map((cell) => <Hex key={cell} cell={cell} fill={0.08} />)}
              {r.hotspots.map((h) => (
                <Marker key={h.cell} position={[h.lat, h.lon]} icon={numberIcon(h.rank)}>
                  <Popup><b>Hotspot #{h.rank}</b> · score {h.score}<ul style={{ paddingLeft: 16, margin: '.3rem 0' }}>{h.reasons.map((x) => <li key={x}>{x}</li>)}</ul></Popup>
                </Marker>
              ))}
              {layers.comp && r.competitors.map((p, i) => (
                <Marker key={i} position={[p.lat, p.lon]} icon={dotIcon(p.category === 'organised_grocery' ? '#c92a2a' : '#868e96', p.category === 'organised_grocery' ? 12 : 7)}>
                  <Tooltip>{p.name || (p.category === 'kirana' ? 'Kirana / grocery' : 'Supermarket')}</Tooltip>
                </Marker>
              ))}
              {layers.stores && <StoreMarkers stores={r.stores} />}
              <FitTo cells={r.cells} deps={[r.id]} />
            </BaseMap>
          </div>
          <div className="card">
            <h2>How the score was built</h2>
            <Breakdown items={r.breakdown} />
          </div>
        </div>

        <div className="stack">
          <Narrative text={r.narrative} source={r.narrative_source} check={r.narrative_check} />
          <div className="card">
            <h2>Scout here first</h2>
            {!r.hotspots.length && <div className="muted">No hotspots stood out.</div>}
            {r.hotspots.map((h) => (
              <div key={h.cell} className="list-item" style={{ alignItems: 'flex-start' }}>
                <div className="hex-label" style={{ flex: 'none' }}>{h.rank}</div>
                <div style={{ flex: 1 }}>
                  <b>Score {h.score}</b>
                  <ul style={{ margin: '.2rem 0', paddingLeft: 18, fontSize: '.88rem' }}>{h.reasons.map((x) => <li key={x}>{x}</li>)}</ul>
                </div>
                {isMgr && <button className="noprint" onClick={() => setTask({ hotspot: h, title: `${r.name}: hotspot #${h.rank}`, assigned_to: '', brief: h.reasons.join('; ') })}>Assign scout</button>}
              </div>
            ))}
          </div>
          <div className="card">
            <h2>What the area is like</h2>
            <div className="kpis">
              <div className="kpi"><b>{fmt.num(f.buildings)}</b><small>OSM buildings ({fmt.num(f.bld_per_km2)}/km²)</small></div>
              <div className="kpi"><b>{f.road_km.lane} km</b><small>residential lanes</small></div>
              <div className="kpi"><b>{c.organised_grocery}</b><small>organised grocery</small></div>
              <div className="kpi"><b>{c.kirana}</b><small>kiranas (OSM)</small></div>
              <div className="kpi"><b>{f.anchors}</b><small>daily-need anchors</small></div>
              <div className="kpi"><b>{c.transit}</b><small>bus stops / stations</small></div>
              <div className="kpi"><b>{c.education}</b><small>schools & colleges</small></div>
              <div className="kpi"><b>{c.health}</b><small>hospitals & clinics</small></div>
              <div className="kpi"><b>{c.food}</b><small>restaurants & cafes</small></div>
              <div className="kpi"><b>{c.office}</b><small>offices</small></div>
              <div className="kpi"><b>{fmt.m(f.savomart_nearest_m)}</b><small>to nearest Savomart</small></div>
              <div className="kpi"><b>{f.savomart_within_2km ?? '—'}</b><small>Savomarts within 2 km</small></div>
            </div>
            <h3 style={{ marginTop: '.8rem' }}>People</h3>
            {f.people.census_population
              ? <div>Census (area-weighted): <b>{fmt.num(f.people.census_population)}</b> people, {fmt.num(f.people.census_households)} households. <small>{f.people.census_source}</small></div>
              : <small>{f.people.note}</small>}
            {f.people.osm_places_with_population?.length > 0 && (
              <div style={{ fontSize: '.85rem', marginTop: '.3rem' }}>OSM places with a population tag: {f.people.osm_places_with_population.map((p) => `${p.name} (${fmt.num(p.population)})`).join(', ')}</div>
            )}
          </div>
          <Sources items={r.data_sources} />
        </div>
      </div>

      {task && <TaskSheet task={task} setTask={setTask} reportId={r.id} onDone={(m) => { setTask(null); setMsg({ kind: 'ok', text: m }) }} />}
    </div>
  )
}

function TaskSheet({ task, setTask, reportId, onDone }) {
  const users = useApi('/api/users')
  const [err, setErr] = useState(null)
  const execs = users.data?.filter((u) => u.role === 'bd_exec') || []
  async function submit(e) {
    e.preventDefault()
    try {
      await api('/api/scout-tasks', { method: 'POST', body: {
        title: task.title, report_id: reportId, hotspot_cell: task.hotspot.cell, brief: task.brief,
        assigned_to: Number(task.assigned_to), radius_m: 400, due_date: task.due_date || null } })
      onDone(`Scouting task sent to ${execs.find((x) => x.id === Number(task.assigned_to))?.name}.`)
    } catch (e2) { setErr(e2) }
  }
  return (
    <>
      <div className="backdrop" onClick={() => setTask(null)} />
      <form className="sheet" onSubmit={submit}>
        <h2>Direct an executive to hotspot #{task.hotspot.rank}</h2>
        <div className="field"><label>Task</label><input value={task.title} onChange={(e) => setTask({ ...task, title: e.target.value })} /></div>
        <div className="field"><label>Brief</label><textarea rows={3} value={task.brief} onChange={(e) => setTask({ ...task, brief: e.target.value })} /></div>
        <div className="grid cols-2">
          <div className="field"><label>Assign to</label>
            <select required value={task.assigned_to} onChange={(e) => setTask({ ...task, assigned_to: e.target.value })}>
              <option value="">Choose BD executive…</option>
              {execs.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </select></div>
          <div className="field"><label>Due</label><input type="date" value={task.due_date || ''} onChange={(e) => setTask({ ...task, due_date: e.target.value })} /></div>
        </div>
        <Err e={err} />
        <div className="row"><button type="button" onClick={() => setTask(null)}>Cancel</button><button className="primary right">Send task</button></div>
      </form>
    </>
  )
}
