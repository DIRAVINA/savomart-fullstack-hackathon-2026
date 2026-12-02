/* Offline-first field capture.
 * - Every lane form autosaves a draft to localStorage on each change (half-filled surveys survive app kills).
 * - "Save" puts a record with a client-generated id in an outbox; the outbox syncs whenever we're online
 *   (on the 'online' event, every 20 s, and on demand). The server de-duplicates by client id, so a
 *   retry after a dropped connection can never double-count a lane.
 * - The last downloaded copy of each work unit is cached so the unit opens with no signal. */
import { useEffect, useState } from 'react'
import { api } from './api'

const QK = 'sitescout.outbox'
const RK = 'sitescout.rejected'
const listeners = new Set()
const emit = () => listeners.forEach((f) => f())

export const getQueue = () => JSON.parse(localStorage.getItem(QK) || '[]')
const setQueue = (q) => { localStorage.setItem(QK, JSON.stringify(q)); emit() }
export const getRejected = () => JSON.parse(localStorage.getItem(RK) || '[]')

export function enqueue(item) {
  // a newer capture of the same lane replaces an older one that hasn't synced yet
  setQueue([...getQueue().filter((x) => x.lane_id !== item.lane_id), item])
  flush()
}

let flushing = false
export async function flush() {
  if (flushing || !navigator.onLine) return
  const q = getQueue()
  if (!q.length) return
  flushing = true
  try {
    const res = await api('/api/field/sync', { method: 'POST', body: { items: q } })
    const done = new Set(res.results.filter((r) => r.ok).map((r) => r.client_id))
    const rejected = res.results.filter((r) => !r.ok)
    if (rejected.length) {
      const byId = Object.fromEntries(q.map((x) => [x.client_id, x]))
      localStorage.setItem(RK, JSON.stringify([...getRejected(), ...rejected.map((r) => ({ ...byId[r.client_id], error: r.error }))].slice(-50)))
    }
    const rejectedIds = new Set(rejected.map((r) => r.client_id))
    setQueue(getQueue().filter((x) => !done.has(x.client_id) && !rejectedIds.has(x.client_id)))
  } catch {
    /* still offline / server unreachable: keep everything and retry later */
  } finally { flushing = false; emit() }
}

export function useSync() {
  const [, force] = useState(0)
  const [online, setOnline] = useState(navigator.onLine)
  useEffect(() => {
    const f = () => force((x) => x + 1)
    listeners.add(f)
    const on = () => { setOnline(true); flush() }
    const off = () => setOnline(false)
    window.addEventListener('online', on); window.addEventListener('offline', off)
    const t = setInterval(flush, 20000)
    flush()
    return () => { listeners.delete(f); window.removeEventListener('online', on); window.removeEventListener('offline', off); clearInterval(t) }
  }, [])
  return { online, pending: getQueue().length, rejected: getRejected(), flushing }
}

export const draftKey = (laneId) => `sitescout.draft.lane.${laneId}`
export const loadDraft = (laneId) => JSON.parse(localStorage.getItem(draftKey(laneId)) || 'null')
export const saveDraft = (laneId, d) => localStorage.setItem(draftKey(laneId), JSON.stringify(d))
export const clearDraft = (laneId) => localStorage.removeItem(draftKey(laneId))

export const cacheUnit = (u) => localStorage.setItem(`sitescout.unit.${u.id}`, JSON.stringify({ ...u, cached_at: new Date().toISOString() }))
export const cachedUnit = (id) => JSON.parse(localStorage.getItem(`sitescout.unit.${id}`) || 'null')
