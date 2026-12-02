import { createContext, useContext, useEffect, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { api, getUserId, ROLE_LABEL, setUserId } from './api'
import AreaExplorer from './pages/AreaExplorer'
import AreaReport from './pages/AreaReport'
import Compare from './pages/Compare'
import Pipeline from './pages/Pipeline'
import PropertyDetail from './pages/PropertyDetail'
import ScoutTasks from './pages/ScoutTasks'
import ExecTasks from './pages/ExecTasks'
import Onboard from './pages/Onboard'
import MyProperties from './pages/MyProperties'
import SurveyRequests from './pages/SurveyRequests'
import CatchmentDetail from './pages/CatchmentDetail'
import FieldUnits from './pages/FieldUnits'
import FieldUnit from './pages/FieldUnit'
import Home from './pages/Home'

const UserCtx = createContext(null)
export const useUser = () => useContext(UserCtx)

const NAV = {
  bd_manager: [['/', 'Home'], ['/areas', 'Area intelligence'], ['/scouting', 'Scouting'], ['/pipeline', 'Property pipeline'], ['/catchments', 'Catchment studies']],
  bd_exec: [['/', 'Home'], ['/exec/tasks', 'Tasks'], ['/exec/onboard', '+ Property'], ['/exec/properties', 'My properties']],
  survey_manager: [['/', 'Home'], ['/catchments', 'Requests']],
  survey_exec: [['/', 'Home'], ['/field', 'My work']],
}
const MOBILE = new Set(['bd_exec', 'survey_exec'])

export default function App() {
  const [users, setUsers] = useState([])
  const [user, setUser] = useState(null)
  const [unread, setUnread] = useState(0)
  const [err, setErr] = useState(null)
  const nav = useNavigate()

  useEffect(() => {
    api('/api/users').then((us) => {
      setUsers(us)
      const u = us.find((x) => String(x.id) === getUserId()) || us[0]
      if (u) { setUserId(u.id); setUser(u) }
    }).catch((e) => setErr(e.message))
  }, [])

  useEffect(() => {
    if (!user) return
    const tick = () => api('/api/inbox').then((d) => setUnread(d.unread)).catch(() => {})
    tick()
    const t = setInterval(tick, 20000)
    return () => clearInterval(t)
  }, [user])

  const switchUser = (id) => {
    const u = users.find((x) => String(x.id) === String(id))
    setUserId(u.id); setUser(u); nav('/')
  }

  if (err) return <main><div className="alert err">Can't reach the API: {err}. Is the backend running?</div></main>
  if (!user) return <main><div className="empty"><span className="spinner" /> Loading…</div></main>
  const mobile = MOBILE.has(user.role)

  return (
    <UserCtx.Provider value={user}>
      <header className="topbar">
        <Link to="/" className="brand"><span className="dot">S</span><span>Savo <em>SiteScout</em></span></Link>
        {!mobile && <nav className="nav">{NAV[user.role].map(([to, l]) => <NavLink key={to} to={to} end={to === '/'}>{l}</NavLink>)}</nav>}
        {mobile && <div style={{ flex: 1 }} />}
        <Link to="/" className="bell" title="Activity">🔔{unread > 0 && <b>{unread}</b>}</Link>
        <label className="roleswitch" title="Demo: switch persona" style={{ margin: 0 }}>
          <select value={user.id} onChange={(e) => switchUser(e.target.value)} aria-label="Switch demo user">
            {users.map((u) => <option key={u.id} value={u.id}>{u.name} · {ROLE_LABEL[u.role]}</option>)}
          </select>
        </label>
      </header>
      <main className={mobile ? 'mobile' : ''}>
        <Routes>
          <Route path="/" element={<Home onRead={() => setUnread(0)} />} />
          <Route path="/areas" element={<Guard roles={['bd_manager']}><AreaExplorer /></Guard>} />
          <Route path="/areas/compare" element={<Compare />} />
          <Route path="/areas/:id" element={<AreaReport />} />
          <Route path="/scouting" element={<Guard roles={['bd_manager']}><ScoutTasks /></Guard>} />
          <Route path="/pipeline" element={<Guard roles={['bd_manager']}><Pipeline /></Guard>} />
          <Route path="/properties/:id" element={<PropertyDetail />} />
          <Route path="/catchments" element={<Guard roles={['bd_manager', 'survey_manager']}><SurveyRequests /></Guard>} />
          <Route path="/catchments/:id" element={<CatchmentDetail />} />
          <Route path="/survey/requests/:id" element={<CatchmentDetail />} />
          <Route path="/exec/tasks" element={<Guard roles={['bd_exec']}><ExecTasks /></Guard>} />
          <Route path="/exec/onboard" element={<Guard roles={['bd_exec', 'bd_manager']}><Onboard /></Guard>} />
          <Route path="/exec/properties" element={<Guard roles={['bd_exec']}><MyProperties /></Guard>} />
          <Route path="/field" element={<Guard roles={['survey_exec']}><FieldUnits /></Guard>} />
          <Route path="/field/units/:id" element={<Guard roles={['survey_exec', 'survey_manager']}><FieldUnit /></Guard>} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
      {mobile && (
        <nav className="bottomnav">
          {NAV[user.role].map(([to, l]) => <NavLink key={to} to={to} end={to === '/'}>{l}</NavLink>)}
        </nav>
      )}
    </UserCtx.Provider>
  )
}

function Guard({ roles, children }) {
  const u = useUser()
  if (!roles.includes(u.role)) {
    return <div className="alert warn">This screen is for {roles.map((r) => ROLE_LABEL[r]).join(' / ')}. Switch persona in the top-right menu.</div>
  }
  return children
}
