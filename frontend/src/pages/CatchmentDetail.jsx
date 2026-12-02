import { useEffect, useState } from 'react'
import { Polyline, Tooltip } from 'react-leaflet'
import { Link, useParams } from 'react-router-dom'
import { api, fmt, useApi } from '../api'
import { useUser } from '../App'
import { BaseMap, FitTo, Hex, Marker, pinIcon } from '../components/map'
import { Alert, Err, Spinner, Status } from '../components/ui'

export default function CatchmentDetail() {
  const { id } = useParams()
  const user = useUser()
  const { data: r, error, reload } = useApi(`/api/catchments/${id}`, { pollMs: 3000, pollWhile: (d) => d.status === 'preparing' }, [id])
  const lanes = useApi(r && r.status !== 'preparing' ? `/api/catchments/${id}/lanes` : null, {}, [r?.status, r?.progress?.done])
  const users = useApi('/api/users')
  const [n, setN] = useState(null)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  useEffect(() => { if (r && n == null) setN(r.suggested_units) }, [r])

  if (error) return <Err e={error} />
  if (!r) return <Spinner />
  const isSM = user.role === 'survey_manager'
  const execs = users.data?.filter((u) => u.role === 'survey_exec') || []
  const unitColor = Object.fromEntries(r.units.map((u) => [u.id, u.color]))
  const canPlan = isSM && ['requested', 'planned'].includes(r.status) && r.progress.done + r.progress.skipped === 0

  async function act(fn, ok) {
    setBusy(true); setMsg(null)
    try { const res = await fn(); if (ok) setMsg({ kind: 'ok', text: ok }); await reload(); lanes.reload?.(); return res } catch (e) { setMsg({ kind: 'err', text: e.message }) } finally { setBusy(false) }
  }
  const doPreview = () => act(async () => setPreview(await api(`/api/catchments/${id}/plan`, { method: 'POST', body: { units: Number(n), commit: false } })))
  const commit = () => act(async () => { await api(`/api/catchments/${id}/plan`, { method: 'POST', body: { units: Number(n), commit: true } }); setPreview(null) }, 'Work units created. Now assign them.')
  const ins = r.insights || {}
  const shownUnits = preview || r.units

  return (
    <div className="stack">
      <div className="card">
        <div className="row between">
          <div>
            <h1>#{r.id} {r.title}</h1>
            <div className="muted">Requested by {r.requested_by} · {fmt.date(r.created_at)}
              {r.property && <> · <Link to={`/properties/${r.property.id}`}>{r.property.code}</Link></>}
              {r.report_id && <> · <Link to={`/areas/${r.report_id}`}>area report #{r.report_id}</Link></>}
              {r.notes && <> · “{r.notes}”</>}</div>
          </div>
          <Status s={r.status} />
        </div>
        {r.status === 'preparing' && <Alert kind="info"><Spinner /> Mapping the lanes in this catchment and checking for reusable survey data…</Alert>}
        {r.status === 'failed' && <Alert kind="err">{r.error} <button onClick={() => act(() => api(`/api/catchments/${id}/retry`, { method: 'POST' }))}>Retry</button></Alert>}
        {r.reuse_info?.coverage != null && (
          <Alert kind={r.status === 'reused' ? 'ok' : 'info'}>
            {r.status === 'reused'
              ? <>✓ <b>No new survey needed.</b> {Math.round(r.reuse_info.coverage * 100)}% of the {r.reuse_info.total_lane_km} km of lanes were surveyed recently (study {r.reuse_info.prior_requests.map((x) => `#${x}`).join(', ')}); insights are built from that data.</>
              : <>{r.reuse_info.total_lane_km} km of lanes in scope. {r.reuse_info.covered_cells > 0
                ? <>{r.reuse_info.covered_cells} cells ({Math.round(r.reuse_info.coverage * 100)}% of lane length) reuse fresh data from study {r.reuse_info.prior_requests.map((x) => `#${x}`).join(', ')}; only the remaining {r.reuse_info.cells_to_survey} cells go to the field.</>
                : 'No reusable survey data nearby, so the whole catchment will be surveyed.'}</>}
            <div style={{ fontSize: '.8rem' }}>Policy: {r.reuse_info.policy}</div>
          </Alert>
        )}
        {msg && <Alert kind={msg.kind}>{msg.text}</Alert>}
      </div>

      <div className="split-r">
        <div className="card" style={{ padding: 0 }}>
          <BaseMap className="map" style={{ height: 600 }}>
            {r.reused_cells.map((c) => <Hex key={'r' + c} cell={c} color="#2f9e44" fill={0.18} weight={0.4} />)}
            {preview
              ? preview.flatMap((u) => u.cells.map((c) => <Hex key={c} cell={c} color={u.color} fill={0.35} weight={0.5} />))
              : r.units.length
                ? r.units.flatMap((u) => u.cells.map((c) => <Hex key={c} cell={c} color={u.color} fill={0.12} weight={0.4} />))
                : r.survey_cells.map((c) => <Hex key={c} cell={c} fill={0.1} weight={0.4} />)}
            {(lanes.data || []).map((l) => (
              <Polyline key={l.id} positions={l.coords} pathOptions={{ weight: 4, opacity: 0.9,
                color: l.status === 'done' ? '#2f9e44' : l.status === 'skipped' ? '#868e96' : unitColor[l.unit_id] || '#782B90',
                dashArray: l.status === 'pending' ? '6 5' : null }}>
                <Tooltip>{l.name || 'Unnamed lane'} · {Math.round(l.length_m)} m · {l.status}</Tooltip>
              </Polyline>
            ))}
            {r.center && <Marker position={[r.center.lat, r.center.lon]} icon={pinIcon()} />}
            {r.cells.length > 0 && <FitTo cells={r.cells} deps={[r.id, r.cells.length]} />}
          </BaseMap>
          <div className="legend" style={{ padding: '.5rem .75rem' }}>
            <span><i style={{ background: '#2f9e44', opacity: .4 }} />reused cells</span><span><i style={{ background: '#2f9e44' }} />lane surveyed</span>
            <span><i style={{ background: '#868e96' }} />skipped</span><span>dashed = pending</span>
          </div>
        </div>

        <div className="stack">
          {canPlan && (
            <div className="card stack">
              <h2>Split into work units</h2>
              <div className="muted" style={{ fontSize: '.88rem' }}>
                The catchment's hexagons are swept around the centre and cut where cumulative lane length is equal, so units are
                contiguous, never overlap and carry similar walking load. Suggested: ~5 km of lanes per surveyor-day → {r.suggested_units} unit(s).
              </div>
              <div className="row">
                <label style={{ margin: 0 }}>Units</label>
                <input type="range" min="1" max="10" value={n || 1} onChange={(e) => { setN(e.target.value); setPreview(null) }} style={{ flex: 1 }} />
                <b>{n}</b>
              </div>
              <div className="row"><button onClick={doPreview} disabled={busy}>Preview</button>
                <button className="primary" onClick={commit} disabled={busy || !preview}>Confirm split</button></div>
            </div>
          )}
          {shownUnits.length > 0 && (
            <div className="card">
              <div className="row between">
                <h2>{preview ? 'Preview' : 'Work units'}</h2>
                {isSM && !preview && r.units.some((u) => !u.assigned_to) && (
                  <button className="primary" disabled={busy} onClick={() => act(() => api(`/api/catchments/${id}/auto-assign`, { method: 'POST' }), 'Assigned by current workload.')}>Auto-assign</button>
                )}
              </div>
              {shownUnits.map((u) => (
                <div key={u.id || u.name} className="list-item">
                  <span style={{ width: 14, height: 14, borderRadius: 4, background: u.color, flex: 'none' }} />
                  <div style={{ flex: 1 }}>
                    <b>{u.name}</b> <small>{u.lane_count} lanes · {(u.length_m / 1000).toFixed(1)} km</small>
                    {!preview && <div className="progress" style={{ marginTop: 4 }}><i style={{ width: (u.lane_count ? 100 * (u.done + u.skipped) / u.lane_count : 0) + '%' }} /></div>}
                  </div>
                  {!preview && (isSM ? (
                    <select style={{ width: 140 }} value={u.assigned_to || ''} disabled={busy}
                      onChange={(e) => act(() => api(`/api/catchments/${id}/units/${u.id}/assign`, { method: 'POST', body: { user_id: Number(e.target.value) } }), `${u.name} assigned.`)}>
                      <option value="" disabled>Assign…</option>{execs.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                    </select>
                  ) : <small>{u.assignee || 'unassigned'}</small>)}
                  {!preview && <Status s={u.status} />}
                  {!preview && isSM && <Link to={`/field/units/${u.id}`} title="Open unit">↗</Link>}
                </div>
              ))}
            </div>
          )}
          {r.progress.total > 0 && (
            <div className="card">
              <h3>Progress</h3>
              <div className="progress"><i style={{ width: r.progress.pct + '%' }} /></div>
              <small>{r.progress.done} surveyed · {r.progress.skipped} skipped · {r.progress.pending} pending · {r.progress.km_done}/{r.progress.km_total} km</small>
              {['planned', 'in_progress'].includes(r.status) && (
                <div className="row" style={{ marginTop: '.5rem' }}>
                  <button disabled={busy} onClick={() => act(() => api(`/api/catchments/${id}/rollup`, { method: 'POST', body: { final: false } }), 'Interim insights updated.')}>Interim roll-up</button>
                  <button className="ghost" disabled={busy} onClick={() => confirm('Close the study with the lanes surveyed so far?') && act(() => api(`/api/catchments/${id}/rollup`, { method: 'POST', body: { final: true } }), 'Study closed; linked property re-evaluated.')}>Close study now</button>
                </div>
              )}
            </div>
          )}
          {ins.computed_at && (
            <div className="card">
              <h2>Catchment insights {!ins.final && <span className="badge amber">interim</span>}</h2>
              <div className="kpis">
                <div className="kpi"><b>{fmt.num(ins.households_estimated)}</b><small>households (est.)</small></div>
                <div className="kpi"><b>{fmt.num(ins.households_observed)}</b><small>households counted</small></div>
                <div className="kpi"><b>{ins.affluence_avg ?? '—'}/5</b><small>avg affluence</small></div>
                <div className="kpi"><b>{ins.apartment_share_pct ?? '—'}%</b><small>apartment / mixed lanes</small></div>
                <div className="kpi"><b>{ins.kiranas_observed}</b><small>kiranas seen</small></div>
                <div className="kpi"><b>{ins.coverage_pct}%</b><small>lane-km covered</small></div>
              </div>
              <table style={{ marginTop: '.6rem' }}><tbody>
                <tr><td className="muted">Method</td><td style={{ fontSize: '.85rem' }}>{ins.estimate_method} ({ins.households_per_lane_km ?? '—'} hh/lane-km × {ins.scope_lane_km} km)</td></tr>
                <tr><td className="muted">Footfall</td><td>{Object.entries(ins.footfall || {}).map(([k, v]) => `${k}: ${v}`).join(' · ') || '—'}</td></tr>
                <tr><td className="muted">Building mix</td><td>{Object.entries(ins.building_mix || {}).map(([k, v]) => `${k}: ${v}`).join(' · ') || '—'}</td></tr>
                <tr><td className="muted">Organised stores seen</td><td>{Object.entries(ins.organised_stores_seen || {}).map(([k, v]) => `${k} (${v})`).join(', ') || 'none'}</td></tr>
                <tr><td className="muted">Lanes skipped</td><td>{ins.lanes_skipped} {Object.keys(ins.skip_reasons || {}).length > 0 && `(${Object.entries(ins.skip_reasons).map(([k, v]) => `${k}: ${v}`).join(', ')})`}</td></tr>
                {ins.reused_from_requests?.length > 0 && <tr><td className="muted">Reused data from</td><td>{ins.reused_from_requests.map((x) => <Link key={x} to={`/catchments/${x}`}>#{x} </Link>)}</td></tr>}
              </tbody></table>
              <small className="muted">Computed {fmt.date(ins.computed_at)}; survey data older than {ins.fresh_window_days} days is ignored.</small>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
