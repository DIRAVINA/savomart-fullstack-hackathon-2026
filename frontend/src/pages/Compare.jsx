import { Link, useSearchParams } from 'react-router-dom'
import { fmt, useApi } from '../api'
import { Err, Grade, Score, Spinner } from '../components/ui'

const ROWS = [
  ['Area (km²)', (r) => r.features.area_km2],
  ['OSM buildings / km²', (r) => r.features.bld_per_km2],
  ['Residential lane km / km²', (r) => r.features.lane_km_per_km2],
  ['Daily-need anchors / km²', (r) => r.features.anchors_per_km2],
  ['Organised grocery / km²', (r) => r.features.organised_per_km2],
  ['Kiranas / km²', (r) => r.features.kirana_per_km2],
  ['Bus stops & stations / km²', (r) => r.features.transit_per_km2],
  ['Main road km / km²', (r) => r.features.major_km_per_km2],
  ['Nearest Savomart', (r) => fmt.m(r.features.savomart_nearest_m)],
]

export default function Compare() {
  const [q] = useSearchParams()
  const { data, error } = useApi(`/api/areas/compare?ids=${q.get('ids')}`)
  if (error) return <Err e={error} />
  if (!data) return <Spinner />
  const best = Math.max(...data.map((r) => r.score))
  return (
    <div className="card">
      <h1>Compare areas</h1>
      <div style={{ overflowX: 'auto' }}>
        <table>
          <thead>
            <tr><th />{data.map((r) => (
              <th key={r.id} style={{ textTransform: 'none' }}>
                <Link to={`/areas/${r.id}`} style={{ fontSize: '1rem' }}>{r.name}</Link>
                <div className="row" style={{ marginTop: '.3rem' }}><Score v={r.score} sm /><Grade g={r.grade} />{r.score === best && <span className="badge yellow">best</span>}</div>
                <small>{fmt.date(r.completed_at)}</small>
              </th>))}
            </tr>
          </thead>
          <tbody>
            {data[0]?.breakdown.map((b, i) => (
              <tr key={b.key}>
                <td><b>{b.label}</b> <small>({Math.round(b.weight * 100)}%)</small></td>
                {data.map((r) => (
                  <td key={r.id}><div className="row"><div className="bar" style={{ width: 90 }}><i style={{ width: r.breakdown[i].score + '%' }} /></div>{Math.round(r.breakdown[i].score)}</div></td>
                ))}
              </tr>
            ))}
            {ROWS.map(([l, fn]) => (
              <tr key={l}><td className="muted">{l}</td>{data.map((r) => <td key={r.id}>{fn(r) ?? '—'}</td>)}</tr>
            ))}
            <tr><td className="muted">Top hotspot</td>{data.map((r) => <td key={r.id} style={{ fontSize: '.85rem' }}>{r.hotspots[0]?.reasons.join('; ') || '—'}</td>)}</tr>
          </tbody>
        </table>
      </div>
    </div>
  )
}
