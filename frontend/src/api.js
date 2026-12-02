import { useCallback, useEffect, useRef, useState } from 'react'

const BASE = import.meta.env.VITE_API_BASE || ''

export const getUserId = () => localStorage.getItem('sitescout.uid')
export const setUserId = (id) => localStorage.setItem('sitescout.uid', String(id))

export class ApiError extends Error {
  constructor(msg, status, data) { super(msg); this.status = status; this.data = data }
}

export async function api(path, { method = 'GET', body, form } = {}) {
  const headers = { 'X-User-Id': getUserId() || '' }
  let payload
  if (form) payload = form
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body) }
  let r
  try {
    r = await fetch(BASE + path, { method, headers, body: payload })
  } catch {
    throw new ApiError('Network error: check your connection.', 0)
  }
  const text = await r.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!r.ok) {
    const d = data?.detail
    const msg = typeof d === 'string' ? d
      : d?.message ? d.message
      : Array.isArray(d) ? d.map((x) => `${x.loc?.slice(-1)[0]}: ${x.msg}`).join('; ')
      : `Request failed (HTTP ${r.status})`
    throw new ApiError(msg, r.status, d)
  }
  return data
}

/** Fetch on mount (and when deps change); optionally keep polling while `pollWhile(data)` is true. */
export function useApi(path, { pollMs = 0, pollWhile } = {}, deps = []) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const timer = useRef()
  const load = useCallback(async () => {
    if (!path) return
    try {
      const d = await api(path)
      setData(d); setError(null)
      if (pollMs && (!pollWhile || pollWhile(d))) timer.current = setTimeout(load, pollMs)
    } catch (e) { setError(e) } finally { setLoading(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, pollMs])
  useEffect(() => { setLoading(true); load(); return () => clearTimeout(timer.current) }, [load, ...deps])
  const reload = useCallback(() => { clearTimeout(timer.current); return load() }, [load])
  return { data, error, loading, reload, setData }
}

export const fmt = {
  inr: (v) => (v == null ? '—' : '₹' + Number(v).toLocaleString('en-IN')),
  num: (v, d = 0) => (v == null ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d })),
  date: (s) => (s ? new Date(s).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—'),
  ago: (s) => {
    if (!s) return '—'
    const m = Math.round((Date.now() - new Date(s).getTime()) / 60000)
    if (m < 1) return 'just now'
    if (m < 60) return `${m} min ago`
    if (m < 1440) return `${Math.round(m / 60)} h ago`
    return `${Math.round(m / 1440)} d ago`
  },
  m: (v) => (v == null ? '—' : v >= 1000 ? `${(v / 1000).toFixed(1)} km` : `${Math.round(v)} m`),
}

export const ROLE_LABEL = {
  bd_manager: 'BD Manager', bd_exec: 'BD Executive', survey_manager: 'Survey Manager', survey_exec: 'Survey Executive',
}

export const uuid = () => (crypto.randomUUID ? crypto.randomUUID()
  : 'id-' + Date.now().toString(36) + Math.random().toString(36).slice(2))

export const photoUrl = (id) => `${BASE}/api/photos/${id}`
