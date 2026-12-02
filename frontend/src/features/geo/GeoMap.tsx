/** The interactive MapLibre map (docs/M6D-DESIGN.md §1, §2): a ward choropleth + cluster bubbles,
 * a heatmap, or the anonymous scatter — switched by the active layer. Zoom and pan are built in.
 *
 * Everything drawn here is anonymous: ward polygons are administrative geometry, and a scatter dot
 * is a displaced, deed-only point (no identity, never a true location). Clicking a dot opens an
 * anonymous card; clicking a ward selects it (to sync with the rankings panel). */

import { useMemo, useRef, useState, useEffect } from 'react'
import Map, {
  Layer,
  NavigationControl,
  Popup,
  Source,
  type MapLayerMouseEvent,
  type MapRef,
} from 'react-map-gl/maplibre'
import 'maplibre-gl/dist/maplibre-gl.css'
import type { Geometry } from 'geojson'

import type { AreaCount, AreaFeature, ScatterPoint } from './geoApi'
import type { LayerKind } from './GeoControls'

const MAP_STYLE = 'https://tiles.openfreemap.org/styles/positron'
const BANGALORE: [number, number] = [77.5946, 12.9716]

// A stable colour per deed category for the scatter layer.
const CATEGORY_COLORS: Record<string, string> = {
  helping_elderly: '#2563eb',
  animals: '#d97706',
  environment: '#059669',
  food_sharing: '#dc2626',
  road_safety: '#7c3aed',
  medical_help: '#db2777',
  community: '#0891b2',
  other: '#6b7280',
}

type Props = {
  areas: AreaFeature[]
  aggregates: AreaCount[]
  points: ScatterPoint[]
  layer: LayerKind
  selectedName: string | null
  focus: [number, number] | null
  onSelectArea: (name: string) => void
}

type PopupInfo = {
  lng: number
  lat: number
  category_label: string
  area_name: string
  verified_on: string
  impact_band: string | null
  beneficiaries_band: string | null
}

export function GeoMap({
  areas,
  aggregates,
  points,
  layer,
  selectedName,
  focus,
  onSelectArea,
}: Props) {
  const mapRef = useRef<MapRef | null>(null)
  const [popup, setPopup] = useState<PopupInfo | null>(null)

  const countByArea = useMemo(() => {
    const byArea: Record<number, number> = {}
    for (const a of aggregates) if (a.area_id !== null) byArea[a.area_id] = a.deed_count
    return byArea
  }, [aggregates])

  const wardFc = useMemo(
    () => ({
      type: 'FeatureCollection' as const,
      features: areas.map((a) => ({
        type: 'Feature' as const,
        geometry: a.boundary as unknown as Geometry,
        properties: { name: a.name, count: countByArea[a.id] ?? 0 },
      })),
    }),
    [areas, countByArea],
  )

  const centroidFc = useMemo(
    () => ({
      type: 'FeatureCollection' as const,
      features: areas
        .map((a) => ({
          type: 'Feature' as const,
          geometry: { type: 'Point' as const, coordinates: a.centroid },
          properties: { name: a.name, count: countByArea[a.id] ?? 0 },
        }))
        .filter((f) => f.properties.count > 0),
    }),
    [areas, countByArea],
  )

  const pointsFc = useMemo(
    () => ({
      type: 'FeatureCollection' as const,
      features: points.map((p) => ({
        type: 'Feature' as const,
        geometry: { type: 'Point' as const, coordinates: p.point },
        properties: {
          category: p.category,
          category_label: p.category_label,
          area_name: p.area_name,
          verified_on: p.verified_on,
          impact_band: p.impact_band,
          beneficiaries_band: p.beneficiaries_band,
        },
      })),
    }),
    [points],
  )

  useEffect(() => {
    if (focus) mapRef.current?.flyTo({ center: focus, zoom: 13, duration: 800 })
  }, [focus])

  const colorMatch: (string | string[])[] = ['match', ['get', 'category']]
  for (const [slug, color] of Object.entries(CATEGORY_COLORS)) colorMatch.push(slug, color)
  colorMatch.push('#6b7280')

  const interactive =
    layer === 'scatter' ? ['scatter-points'] : layer === 'choropleth' ? ['ward-fill'] : []

  function handleClick(e: MapLayerMouseEvent) {
    const feature = e.features?.[0]
    if (!feature) return
    if (feature.layer.id === 'ward-fill') {
      onSelectArea(String(feature.properties?.name ?? ''))
    } else if (feature.layer.id === 'scatter-points') {
      const p = feature.properties ?? {}
      setPopup({
        lng: e.lngLat.lng,
        lat: e.lngLat.lat,
        category_label: String(p.category_label ?? ''),
        area_name: String(p.area_name ?? ''),
        verified_on: String(p.verified_on ?? ''),
        impact_band: (p.impact_band as string | null) ?? null,
        beneficiaries_band: (p.beneficiaries_band as string | null) ?? null,
      })
    }
  }

  return (
    <Map
      ref={mapRef}
      mapStyle={MAP_STYLE}
      initialViewState={{ longitude: BANGALORE[0], latitude: BANGALORE[1], zoom: 10.5 }}
      interactiveLayerIds={interactive}
      onClick={handleClick}
      style={{ width: '100%', height: '100%' }}
    >
      <NavigationControl position="top-right" />

      {layer === 'choropleth' && (
        <Source id="wards" type="geojson" data={wardFc}>
          <Layer
            id="ward-fill"
            type="fill"
            paint={{
              'fill-color': [
                'interpolate',
                ['linear'],
                ['get', 'count'],
                0,
                '#f1f5f9',
                1,
                '#bbf7d0',
                10,
                '#4ade80',
                50,
                '#16a34a',
                200,
                '#166534',
              ],
              'fill-opacity': 0.6,
            }}
          />
          <Layer
            id="ward-outline"
            type="line"
            paint={{ 'line-color': '#94a3b8', 'line-width': 0.5 }}
          />
          <Layer
            id="ward-selected"
            type="line"
            filter={['==', ['get', 'name'], selectedName ?? '']}
            paint={{ 'line-color': '#047857', 'line-width': 3 }}
          />
        </Source>
      )}

      {layer === 'choropleth' && (
        <Source id="ward-centroids" type="geojson" data={centroidFc}>
          <Layer
            id="ward-bubbles"
            type="circle"
            paint={{
              'circle-color': '#047857',
              'circle-opacity': 0.8,
              'circle-radius': ['interpolate', ['linear'], ['get', 'count'], 1, 4, 50, 14, 200, 24],
            }}
          />
        </Source>
      )}

      {layer === 'heatmap' && (
        <Source id="heat" type="geojson" data={pointsFc}>
          <Layer
            id="heatmap-layer"
            type="heatmap"
            paint={{ 'heatmap-radius': 18, 'heatmap-opacity': 0.8 }}
          />
        </Source>
      )}

      {layer === 'scatter' && (
        <Source id="scatter" type="geojson" data={pointsFc}>
          <Layer
            id="scatter-points"
            type="circle"
            paint={{
              'circle-radius': 5,
              'circle-color': colorMatch as unknown as string,
              'circle-opacity': 0.8,
              'circle-stroke-color': '#ffffff',
              'circle-stroke-width': 1,
            }}
          />
        </Source>
      )}

      {popup && (
        <Popup
          longitude={popup.lng}
          latitude={popup.lat}
          anchor="bottom"
          onClose={() => setPopup(null)}
          closeOnClick={false}
        >
          <div className="text-sm">
            <div className="font-semibold">{popup.category_label}</div>
            <div className="text-gray-600">{popup.area_name}</div>
            <div className="text-gray-600">Verified {popup.verified_on}</div>
            {popup.impact_band && <div className="text-gray-600">Impact: {popup.impact_band}</div>}
            {popup.beneficiaries_band && (
              <div className="text-gray-600">Beneficiaries: {popup.beneficiaries_band}</div>
            )}
          </div>
        </Popup>
      )}
    </Map>
  )
}
