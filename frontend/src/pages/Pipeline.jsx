import { useState } from 'react'
import { Popup } from 'react-leaflet'
import { Link } from 'react-router-dom'
import { fmt, photoUrl, useApi } from '../api'
import { BaseMap, FitTo, Marker, pinIcon, StoreMarkers } from '../components/map'
import { Err, Rec, Score, Spinner } from '../components/ui'

const REC_COLOR = { PROCEED: '#2f9e44', REVIEW: '#d98e04', REJECT: '#c92a2a' }

export function PropertyCard({ p }) {
  return (
    <Link to={`/properties/${p.id}`} className="kcard">
      {p.cover_photo && <img className="thumb" src={photoUrl(p.cover_photo)} alt="" loading="lazy" />}
      <div className="row" style={{ marginTop: p.cover_photo ? '.4rem' : 0 }}>
        <Score v={p.score} sm />
        <div style={{ flex: 1, minWidth: 0 }}>
          <b style={{ fontSize: '.9rem' }}>{p.title}</b>
          <div className="muted" style={{ fontSize: '.78rem' }}>{p.code} · {p.locality || '—'}</div>
        </div>
      </div>
      <div className="row" style={{ marginTop: '.35rem', fontSize: '.8rem' }}>
        {p.eval_status !== 'done' ? <span className="badge grey">evaluating…</span> : <Rec r={p.recommendation} />}
        <span className="muted">{fmt.inr(p.rent_monthly)}/mo · {fmt.num(p.carpet_sqft)} sq ft</span>
      </div>
      {p.flags?.length > 0 && <div style={{ fontSize: '.75rem', color: '#a86f00', marginTop: '.25rem' }}>⚠ {p.flags.length} data flag{p.flags.length > 1 ? 's' : ''}</div>}
      <div className="muted" style={{ fontSize: '.72rem', marginTop: '.2rem' }}>by {p.created_by_name} · updated {fmt.ago(p.updated_at)}</div>
    </Link>
  )
}

export default function Pipeline() {
  const props = useApi('/api/properties', { pollMs: 8000, pollWhile: (d) => d.some((p) => p.eval_status !== 'done') })
  const meta = useApi('/api/properties/meta')
  const stores = useApi('/api/stores')
  const [view, setView] = useState('board')
  if (props.error) return <Err e={props.error} />
  if (!props.data || !meta.data) return <Spinner />
  const by = Object.fromEntries(meta.data.stages.map((s) => [s.key, []]))
  props.data.forEach((p) => by[p.stage]?.push(p))
  return (
    <div className="stack">
      <div className="row between">
        <h1>Property pipeline</h1>
        <div className="chips">
          {[['board', 'Board'], ['map', 'Map']].map(([k, l]) => <button key={k} className={'chip' + (view === k ? ' on' : '')} onClick={() => setView(k)}>{l}</button>)}
        </div>
      </div>
      {view === 'board' ? (
        <div className="kanban">
          {meta.data.stages.map((s) => (
            <div key={s.key} className="kcol">
              <h3><span>{s.label}</span><span>{by[s.key].length}</span></h3>
              {by[s.key].sort((a, b) => (b.score ?? 0) - (a.score ?? 0)).map((p) => <PropertyCard key={p.id} p={p} />)}
            </div>
          ))}
        </div>
      ) : (
        <BaseMap className="map tall">
          {props.data.map((p) => (
            <Marker key={p.id} position={[p.location.lat, p.location.lon]} icon={pinIcon(REC_COLOR[p.recommendation] || '#782B90')}>
              <Popup><Link to={`/properties/${p.id}`}><b>{p.code}</b> {p.title}</Link><br />{p.stage_label} · score {p.score ?? '—'}</Popup>
            </Marker>
          ))}
          <StoreMarkers stores={stores.data?.stores} />
          {props.data.length > 0 && <FitTo points={props.data.map((p) => [p.location.lat, p.location.lon])} deps={[props.data.length]} maxZoom={15} />}
        </BaseMap>
      )}
    </div>
  )
}
