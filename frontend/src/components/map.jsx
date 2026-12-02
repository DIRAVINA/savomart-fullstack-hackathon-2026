import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { cellToBoundary } from 'h3-js'
import { useEffect } from 'react'
import { MapContainer, Marker, Polygon, TileLayer, useMap } from 'react-leaflet'

export const CHENNAI = [13.0475, 80.2090]

export function BaseMap({ center = CHENNAI, zoom = 11, className = 'map', children, ...rest }) {
  return (
    <MapContainer center={center} zoom={zoom} className={className} preferCanvas scrollWheelZoom {...rest}>
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        maxZoom={19}
      />
      {children}
    </MapContainer>
  )
}

export function FitTo({ points, cells, padding = 30, maxZoom = 16, deps = [] }) {
  const map = useMap()
  useEffect(() => {
    let pts = points || []
    if (cells?.length) pts = pts.concat(cells.flatMap((c) => cellToBoundary(c)))
    if (pts.length) map.fitBounds(L.latLngBounds(pts), { padding: [padding, padding], maxZoom })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  return null
}

export function Hex({ cell, color = '#782B90', fill = 0.25, weight = 1, onClick, children }) {
  return (
    <Polygon positions={cellToBoundary(cell)} pathOptions={{ color, weight, fillOpacity: fill, fillColor: color }}
      eventHandlers={onClick ? { click: () => onClick(cell) } : undefined}>
      {children}
    </Polygon>
  )
}

export const numberIcon = (n) => L.divIcon({ className: '', html: `<div class="hex-label">${n}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] })
export const storeIcon = L.divIcon({ className: '', html: '<div class="store-pin">S</div>', iconSize: [22, 22], iconAnchor: [11, 11] })
export const pinIcon = (color = '#782B90') => L.divIcon({
  className: '', iconSize: [26, 36], iconAnchor: [13, 34],
  html: `<svg width="26" height="36" viewBox="0 0 26 36"><path d="M13 1C6.4 1 1 6.3 1 12.9 1 22 13 35 13 35s12-13 12-22.1C25 6.3 19.6 1 13 1z" fill="${color}" stroke="#FFF200" stroke-width="2"/><circle cx="13" cy="13" r="4.5" fill="#FFF200"/></svg>`,
})
export const dotIcon = (color, size = 10) => L.divIcon({
  className: '', iconSize: [size, size], iconAnchor: [size / 2, size / 2],
  html: `<div style="width:${size}px;height:${size}px;border-radius:50%;background:${color};border:1.5px solid #fff;box-shadow:0 0 2px #0008"></div>`,
})

export function StoreMarkers({ stores }) {
  return (stores || []).map((s) => (
    <Marker key={s.id} position={[s.lat, s.lon]} icon={storeIcon} title={`Savomart: ${s.name}`} />
  ))
}

/** purple ramp 0..100 */
export function ramp(v) {
  const t = Math.max(0, Math.min(1, (v ?? 0) / 100))
  const a = [246, 239, 249], b = [120, 43, 144]
  const c = a.map((x, i) => Math.round(x + (b[i] - x) * t))
  return `rgb(${c.join(',')})`
}

export { Marker, Polygon, useMap }
