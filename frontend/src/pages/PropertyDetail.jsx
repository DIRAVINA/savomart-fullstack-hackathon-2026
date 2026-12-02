import { useState } from 'react'
import { Circle, Tooltip, useMapEvents } from 'react-leaflet'
import { Link, useParams } from 'react-router-dom'
import { api, fmt, photoUrl, useApi } from '../api'
import { useUser } from '../App'
import { BaseMap, dotIcon, FitTo, Marker, pinIcon, StoreMarkers } from '../components/map'
import { Alert, Breakdown, Err, Narrative, Rec, Score, Sources, Spinner, Status } from '../components/ui'

const FLOOR = { ground: 'Ground', ground_plus_first: 'Ground + 1st', first: '1st floor', basement: 'Basement', other: 'Other' }
const STAGE_BTN = { SHORTLISTED: 'Shortlist', SITE_VISIT: 'Ask exec: site visit & docs', CATCHMENT_STUDY: 'Send to catchment study',
  NEGOTIATION: 'Start negotiation', APPROVED: 'Approve', ON_HOLD: 'Put on hold', REJECTED: 'Reject' }

function MovePin({ onPick }) {
  useMapEvents({ click: (e) => onPick([e.latlng.lat, e.latlng.lng]) })
  return null
}

export default function PropertyDetail() {
  const { id } = useParams()
  const user = useUser()
  const { data: p, error, reload } = useApi(`/api/properties/${id}`, { pollMs: 3000, pollWhile: (d) => d.eval_status !== 'done' && d.eval_status !== 'failed' }, [id])
  const stores = useApi('/api/stores')
  const [move, setMove] = useState(null)
  const [note, setNote] = useState('')
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [edit, setEdit] = useState(null)
  const [radius, setRadius] = useState(1000)
  const [verIdx, setVerIdx] = useState(0)
  const [pinMode, setPinMode] = useState(null)

  if (error) return <Err e={error} />
  if (!p) return <Spinner />
  const isMgr = user.role === 'bd_manager'
  const canEdit = isMgr || p.created_by === user.id
  const ev = p.evaluations[verIdx]
  const prevEv = p.evaluations[verIdx + 1]
  const d = p.details || {}
  const loc = [p.location.lat, p.location.lon]

  async function act(fn, ok) {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg({ kind: 'ok', text: ok }); await reload() } catch (e) { setMsg({ kind: 'err', text: e.message }) } finally { setBusy(false) }
  }
  const doMove = () => act(async () => { await api(`/api/properties/${id}/transition`, { method: 'POST', body: { to_stage: move, note } }); setMove(null); setNote('') }, 'Stage updated.')
  const reqCatch = () => act(() => api('/api/catchments', { method: 'POST', body: { target_type: 'property', property_id: p.id, radius_m: radius } }), 'Catchment study requested. The survey team has been notified.')

  return (
    <div className="stack">
      {/* ------------- 30-second decision band */}
      <div className="card">
        <div className="row" style={{ alignItems: 'flex-start' }}>
          <Score v={p.score} />
          <div style={{ flex: 1, minWidth: 220 }}>
            <h1 style={{ marginBottom: '.2rem' }}>{p.title}</h1>
            <div className="row" style={{ fontSize: '.88rem' }}>
              <span className="badge">{p.code}</span><span className="badge yellow">{p.stage_label}</span>
              {p.eval_status === 'done' ? <Rec r={p.recommendation} /> : p.eval_status === 'failed' ? <span className="badge red">evaluation failed</span> : <span className="badge grey"><Spinner /> evaluating…</span>}
              <span className="muted">{p.locality}{p.pincode && ` · ${p.pincode}`} · by {p.created_by_name} {fmt.ago(p.created_at)}</span>
            </div>
          </div>
          <div className="row noprint">
            {isMgr && <button onClick={() => window.print()}>Decision pack (PDF)</button>}
            {isMgr && <button onClick={() => act(() => api(`/api/properties/${id}/reevaluate`, { method: 'POST' }), 'Re-evaluation started.')} disabled={busy}>↻ Re-evaluate</button>}
          </div>
        </div>
        <div className="kpis" style={{ marginTop: '.8rem' }}>
          <div className="kpi"><b>{fmt.inr(d.rent_monthly)}</b><small>rent / month{ev?.features?.rent_psf && ` (₹${ev.features.rent_psf}/sq ft)`}</small></div>
          <div className="kpi"><b>{fmt.num(d.carpet_sqft)}</b><small>sq ft carpet</small></div>
          <div className="kpi"><b>{d.frontage_ft ?? '—'} ft</b><small>frontage</small></div>
          <div className="kpi"><b>{FLOOR[d.floor] || '—'}</b><small>floor</small></div>
          <div className="kpi"><b>{fmt.m(ev?.features?.sav_nearest_m)}</b><small>nearest Savomart</small></div>
          <div className="kpi"><b>{ev?.features?.organised_1km ?? '—'}</b><small>organised grocers ≤1 km</small></div>
        </div>
        {ev && (
          <div className="grid cols-2" style={{ marginTop: '.8rem' }}>
            <div><h3 style={{ color: 'var(--green)' }}>Why it could work</h3><ul style={{ margin: 0, paddingLeft: 18 }}>{ev.insights.length ? ev.insights.map((x) => <li key={x}>{x}</li>) : <li className="muted">No standout positives.</li>}</ul></div>
            <div><h3 style={{ color: 'var(--red)' }}>Risks</h3><ul style={{ margin: 0, paddingLeft: 18 }}>{ev.risks.length ? ev.risks.map((x) => <li key={x}>{x}</li>) : <li className="muted">None flagged.</li>}</ul></div>
          </div>
        )}
        {msg && <div style={{ marginTop: '.6rem' }}><Alert kind={msg.kind}>{msg.text}</Alert></div>}
      </div>

      {/* ------------- actions */}
      {isMgr && (
        <div className="card noprint">
          <h3>Decide</h3>
          {p.allowed_transitions.length === 0 && <div className="muted">Final stage.</div>}
          <div className="row">
            {p.allowed_transitions.map((s) => (
              <button key={s} className={s === 'REJECTED' ? 'danger' : move === s ? 'primary' : ''} onClick={() => setMove(s)}>{STAGE_BTN[s] || s}</button>
            ))}
          </div>
          {move && (
            <div className="row" style={{ marginTop: '.6rem' }}>
              <input style={{ flex: 1 }} placeholder={['REJECTED', 'ON_HOLD'].includes(move) || p.stage === 'REJECTED' ? 'Reason (required)' : 'Note for the executive (optional)'} value={note} onChange={(e) => setNote(e.target.value)} />
              <button className="primary" onClick={doMove} disabled={busy}>Confirm: {STAGE_BTN[move]}</button>
              <button className="ghost" onClick={() => setMove(null)}>Cancel</button>
            </div>
          )}
          <div className="row" style={{ marginTop: '.8rem', borderTop: '1px solid var(--line)', paddingTop: '.8rem' }}>
            <span>Catchment study radius</span>
            <select style={{ width: 120 }} value={radius} onChange={(e) => setRadius(Number(e.target.value))}>{[500, 750, 1000, 1500, 2000].map((r) => <option key={r} value={r}>{r} m</option>)}</select>
            <button onClick={reqCatch} disabled={busy}>Request catchment study</button>
          </div>
        </div>
      )}

      <div className="split-r">
        <div className="stack">
          <div className="card" style={{ padding: 0 }}>
            <BaseMap className="map" style={{ height: 380 }}>
              <Marker position={loc} icon={pinIcon()} />
              {p.device_location && <Marker position={[p.device_location.lat, p.device_location.lon]} icon={dotIcon('#3b5bdb')}><Tooltip>Phone location at submission</Tooltip></Marker>}
              <Circle center={loc} radius={500} pathOptions={{ color: '#782B90', fillOpacity: 0.04, dashArray: '4 4' }} />
              {(ev?.features?.competitors || []).map((c, i) => <Marker key={i} position={[c.lat, c.lon]} icon={dotIcon('#c92a2a', 12)}><Tooltip>{c.name} · {c.distance_m} m</Tooltip></Marker>)}
              <StoreMarkers stores={stores.data?.stores} />
              {pinMode && <MovePin onPick={(pt) => setPinMode(pt)} />}
              {Array.isArray(pinMode) && <Marker position={pinMode} icon={pinIcon('#d98e04')} />}
              <FitTo points={[loc]} deps={[p.id]} maxZoom={15} />
            </BaseMap>
            <div className="legend" style={{ padding: '.5rem .75rem' }}>
              <span><i style={{ background: '#782B90' }} />property</span><span><i style={{ background: '#c92a2a' }} />organised competitor</span>
              <span><i style={{ background: '#FFF200', border: '1px solid #782B90' }} />Savomart</span><span><i style={{ background: '#3b5bdb' }} />phone at submit</span>
            </div>
          </div>

          {ev && (
            <div className="card">
              <div className="row between">
                <h2>Evaluation v{ev.version} <small className="muted">({ev.trigger}, {fmt.date(ev.created_at)})</small></h2>
                {p.evaluations.length > 1 && (
                  <select style={{ width: 'auto' }} value={verIdx} onChange={(e) => setVerIdx(Number(e.target.value))}>
                    {p.evaluations.map((e, i) => <option key={e.id} value={i}>v{e.version}: {e.score} ({e.trigger})</option>)}
                  </select>
                )}
              </div>
              {prevEv && <Alert kind="info">Score changed {prevEv.score} → {ev.score} since v{prevEv.version}{ev.catchment_id && ` after catchment study #${ev.catchment_id}`}.</Alert>}
              <Breakdown items={ev.breakdown} />
            </div>
          )}
          {ev && <Narrative text={ev.narrative} source={ev.narrative_source} check={ev.narrative_check} />}
          {ev && <Sources items={ev.data_sources} />}
        </div>

        <div className="stack">
          {p.photos.length > 0 && <div className="card"><h3>Photos</h3><div className="photos">{p.photos.map((ph) => <a key={ph.id} href={photoUrl(ph.id)} target="_blank" rel="noreferrer"><img src={photoUrl(ph.id)} alt={ph.caption || ''} /></a>)}</div></div>}
          {p.flags.length > 0 && (
            <div className="card"><h3>Data quality</h3>{p.flags.map((f) => <Alert key={f.code} kind={f.severity === 'high' ? 'err' : 'warn'}>{f.message}</Alert>)}</div>
          )}
          <div className="card">
            <div className="row between"><h3>Details</h3>{canEdit && <button className="ghost noprint" onClick={() => setEdit(edit ? null : { rent_monthly: d.rent_monthly ?? '', carpet_sqft: d.carpet_sqft ?? '', frontage_ft: d.frontage_ft ?? '' })}>{edit ? 'Close' : '✎ Fix data'}</button>}</div>
            {edit ? (
              <div className="stack">
                {[['rent_monthly', 'Rent / month (₹)'], ['carpet_sqft', 'Carpet sq ft'], ['frontage_ft', 'Frontage ft']].map(([k, l]) => (
                  <div key={k} className="field"><label>{l}</label><input type="number" value={edit[k]} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></div>
                ))}
                <button onClick={() => setPinMode(pinMode ? null : true)}>{pinMode ? 'Tap the map to place the corrected pin' : '📍 Correct the pin on the map'}</button>
                <button className="primary" disabled={busy} onClick={() => act(async () => {
                  const body = { details: Object.fromEntries(Object.entries(edit).map(([k, v]) => [k, v === '' ? null : Number(v)])), note: 'Data corrected' }
                  if (Array.isArray(pinMode)) { body.lat = pinMode[0]; body.lon = pinMode[1] }
                  await api(`/api/properties/${id}`, { method: 'PATCH', body }); setEdit(null); setPinMode(null)
                }, 'Saved. Re-evaluating with the corrected data.')}>Save & re-evaluate</button>
              </div>
            ) : (
              <table><tbody>
                <tr><td className="muted">Address</td><td>{p.address || '—'}</td></tr>
                <tr><td className="muted">Type</td><td>{d.property_type?.replaceAll('_', ' ') || '—'}</td></tr>
                <tr><td className="muted">Deposit</td><td>{d.deposit_months ? `${d.deposit_months} months` : '—'}</td></tr>
                <tr><td className="muted">Ceiling</td><td>{d.ceiling_ft ? `${d.ceiling_ft} ft` : '—'}</td></tr>
                <tr><td className="muted">Parking / power</td><td>{d.parking_slots ?? '—'} slots · {d.power_kva ?? '—'} kVA</td></tr>
                <tr><td className="muted">Availability</td><td>{{ immediate: 'Immediate', '1_3_months': '1–3 months', '3_plus_months': '3+ months' }[d.availability] || '—'}</td></tr>
                <tr><td className="muted">Owner</td><td>{d.owner_name || '—'} {d.owner_phone && <a href={`tel:${d.owner_phone}`}>{d.owner_phone}</a>}</td></tr>
                <tr><td className="muted">Notes</td><td>{d.notes || '—'}</td></tr>
                <tr><td className="muted">GPS</td><td>{p.location.lat.toFixed(5)}, {p.location.lon.toFixed(5)}{p.gps_accuracy_m && ` (±${Math.round(p.gps_accuracy_m)} m)`}</td></tr>
              </tbody></table>
            )}
          </div>
          {p.nearby.length > 0 && <Alert kind="warn">Other properties within 300 m: {p.nearby.map((n) => <span key={n.id}><Link to={`/properties/${n.id}`}>{n.code}</Link> ({n.distance_m} m) </span>)}</Alert>}
          {p.catchments.length > 0 && (
            <div className="card"><h3>Catchment studies</h3>
              {p.catchments.map((c) => (
                <Link key={c.id} to={`/catchments/${c.id}`} className="list-item" style={{ color: 'inherit' }}>
                  <div style={{ flex: 1 }}>#{c.id} · {fmt.ago(c.created_at)}{c.insights?.households_estimated && <div className="muted" style={{ fontSize: '.82rem' }}>~{fmt.num(c.insights.households_estimated)} households · affluence {c.insights.affluence_avg}/5</div>}</div>
                  <Status s={c.status} />
                </Link>))}
            </div>
          )}
          <div className="card">
            <h3>History</h3>
            <ul className="timeline">
              {[...p.events].reverse().map((e) => (
                <li key={e.id}>
                  <b>{e.actor}</b> · {e.action.replaceAll('_', ' ')}{e.to && <> → <span className="badge">{e.to}</span></>}
                  {e.note && <div style={{ fontSize: '.88rem' }}>{e.note}</div>}
                  <small>{fmt.date(e.at)}</small>
                </li>
              ))}
            </ul>
            <form className="row noprint" style={{ marginTop: '.5rem' }} onSubmit={(e) => { e.preventDefault(); act(async () => { await api(`/api/properties/${id}/comment`, { method: 'POST', body: { note: e.target.c.value } }); e.target.reset() }, 'Comment added.') }}>
              <input name="c" required placeholder="Add a comment…" style={{ flex: 1 }} /><button>Post</button>
            </form>
          </div>
        </div>
      </div>
    </div>
  )
}
