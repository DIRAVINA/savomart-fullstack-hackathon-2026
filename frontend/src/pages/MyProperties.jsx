import { Link } from 'react-router-dom'
import { useApi } from '../api'
import { Empty, Err, Spinner } from '../components/ui'
import { PropertyCard } from './Pipeline'

export default function MyProperties() {
  const { data, error } = useApi('/api/properties?mine=true', { pollMs: 6000, pollWhile: (d) => d.some((p) => p.eval_status !== 'done') })
  if (error) return <Err e={error} />
  if (!data) return <Spinner />
  return (
    <div className="stack">
      <div className="row between"><h1>My properties</h1><Link className="btn primary" to="/exec/onboard">+ New</Link></div>
      {!data.length && <Empty>Nothing onboarded yet.</Empty>}
      {data.map((p) => (
        <div key={p.id}>
          <div className="muted" style={{ fontSize: '.8rem' }}>{p.stage_label}</div>
          <PropertyCard p={p} />
        </div>
      ))}
    </div>
  )
}
