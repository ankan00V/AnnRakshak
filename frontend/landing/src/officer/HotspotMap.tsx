import 'leaflet/dist/leaflet.css'
import { Circle, CircleMarker, MapContainer, Rectangle, TileLayer, Tooltip } from 'react-leaflet'
import { useNavigate } from 'react-router-dom'
import type { Hotspots } from '../api/types'
import { densityGrid, shade } from './density'
import { useOT } from './lang'

export const STATUS_COLOR: Record<Hotspots['points'][number]['status'], string> = {
  confirmed: '#b0472a',
  awaiting_expert: '#2f6fa8',
  suspected: '#c8862d',
  // An expert said it is none of the problems we know. Its own colour, and no
  // ring: nobody knows what it is, so nobody knows how it spreads.
  other: '#6b5b95',
}

// OSM's public tiles are fine for demos; set VITE_MAP_TILE_URL for production.
const TILE_URL = import.meta.env.VITE_MAP_TILE_URL ?? 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'

const LEVEL_COLOR: Record<string, string> = { high: '#b0472a', medium: '#c8862d', low: '#3d6b4a' }

export type MapLayers = { cases: boolean; alerts: boolean; radius: boolean; density: boolean }

export default function HotspotMap({ data, layers }: { data: Hotspots; layers: MapLayers }) {
  const navigate = useNavigate()
  const { t, tn, date } = useOT()
  const cells = layers.density ? densityGrid(data.points) : []
  const busiest = cells[0]?.count ?? 1
  const level = (l: string) => t(l === 'high' ? 'offRiskHigh' : l === 'medium' ? 'offRiskMedium' : 'offRiskLow')
  const trig = (k: string) => (t(`offTrig_${k}`) === `offTrig_${k}` ? k : t(`offTrig_${k}`))
  return (
    <MapContainer center={[19.4, 76.6]} zoom={6.4} zoomSnap={0.2} scrollWheelZoom={false}
      className="w-full h-full rounded-2xl z-0" attributionControl>
      <TileLayer
        url={TILE_URL}
        maxZoom={18}
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
      />
      {cells.map((c) => (
        <Rectangle key={`d${c.center.join(',')}`} bounds={c.bounds}
          pathOptions={{ color: '#7a2a14', weight: 0.5, fillColor: '#b0472a', fillOpacity: shade(c.count, busiest) }}>
          <Tooltip>
            <strong>{tn('offCases', c.count)}</strong>
            {c.confirmed > 0 && <><br />{t('offDensityConfirmed', { n: c.confirmed })}</>}
          </Tooltip>
        </Rectangle>
      ))}
      {layers.alerts && data.active_alerts.map((a, i) => (
        <CircleMarker key={`a${i}`} center={[a.lat, a.lon]} radius={5}
          pathOptions={{ color: LEVEL_COLOR[a.level] ?? '#888', weight: 1, fillOpacity: 0.25, dashArray: '2 3' }}>
          <Tooltip>{a.name} — {level(a.level)} ({trig(a.trigger)}) · {a.district}</Tooltip>
        </CircleMarker>
      ))}
      {/* Rings only where a person confirmed the problem: an AI guess or a
          case still waiting for an expert never draws a danger zone. */}
      {layers.radius && data.points.filter((p) => p.status === 'confirmed').map((p) => (
        <Circle key={`r${p.problem_id}`} center={[p.lat, p.lon]} radius={data.radius_km * 1000}
          pathOptions={{ color: STATUS_COLOR.confirmed, weight: 1, fillOpacity: 0.06, dashArray: '4 4' }} />
      ))}
      {layers.cases && data.points.map((p) => (
        <CircleMarker key={p.problem_id} center={[p.lat, p.lon]} radius={p.status === 'confirmed' ? 9 : 7}
          pathOptions={{ color: '#fff', weight: 2, fillColor: STATUS_COLOR[p.status] ?? '#888', fillOpacity: 0.95 }}
          // A pin is a field somebody farms: clicking it opens that field —
          // but only where this officer may identify it. Elsewhere the server
          // sends no farm id on purpose, and following it anyway landed them
          // on /officer/farm/null and "farm not found".
          eventHandlers={p.farm_id != null
            ? { click: () => navigate(`/officer/farm/${p.farm_id}`) }
            : {}}>
          <Tooltip>
            <strong>{p.name ?? t('offUnknownProblem')}</strong><br />
            {p.farmer_name ? `${p.farmer_name} · ` : ''}{t(`crop_${p.crop}`)} · {p.district}{p.on ? ` · ${date(p.on)}` : ''}<br />
            <span style={{ opacity: 0.7 }}>
              {t(`offPin_${p.status}`)}
              {/* An officer is shown their own desk's fields by name; a pin
                  in their district that is a colleague's is locked too, so
                  "outside your districts" was not why. */}
              {' — '}{p.farm_id != null ? t('offPinOpen') : t('offPinNotYours')}
            </span>
          </Tooltip>
        </CircleMarker>
      ))}
    </MapContainer>
  )
}
