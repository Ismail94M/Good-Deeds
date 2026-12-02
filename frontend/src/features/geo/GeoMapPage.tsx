/** The Good Deeds map (docs/M6D-DESIGN.md): an interactive map of where anonymous good-deed
 * activity is happening across the city, with a time/category/layer filter, a statistics panel and
 * the fair area-vs-area ranking. Filters drive the map, stats and rankings together.
 *
 * Anonymity (Revision 2026-12-02): a dot is a deed, never a person; nothing here shows or links to
 * a contributor, and no deed's true coordinate is exposed. */

import { lazy, Suspense, useMemo, useState } from 'react'
import {
  useGeoAggregates,
  useGeoAreas,
  useGeoPoints,
  useGeoStats,
  useAreaRankings,
} from './geoQueries'
import { GeoControls, type LayerKind } from './GeoControls'
import { GeoStats } from './GeoStats'
import { AreaRankings } from './AreaRankings'

// Lazy so the ~1 MB MapLibre chunk loads only when the map is shown, not on app start.
const GeoMap = lazy(() => import('./GeoMap').then((m) => ({ default: m.GeoMap })))

export function GeoMapPage() {
  const [period, setPeriod] = useState('30')
  const [category, setCategory] = useState<string | null>(null)
  const [layer, setLayer] = useState<LayerKind>('choropleth')
  const [selectedName, setSelectedName] = useState<string | null>(null)
  const [focus, setFocus] = useState<[number, number] | null>(null)

  const filter = { period, category }
  const areas = useGeoAreas()
  const aggregates = useGeoAggregates(filter)
  const points = useGeoPoints(filter, layer !== 'choropleth')
  const stats = useGeoStats(period)
  const rankings = useAreaRankings({ period })

  const centroidByName = useMemo(() => {
    const map: Record<string, [number, number]> = {}
    for (const a of areas.data?.areas ?? []) map[a.name] = a.centroid
    return map
  }, [areas.data])

  function selectArea(name: string) {
    setSelectedName(name)
    const centroid = centroidByName[name]
    if (centroid) setFocus([centroid[0], centroid[1]])
  }

  return (
    <div className="mx-auto max-w-6xl p-4">
      <h1 className="mb-1 text-2xl font-semibold">Good deeds map</h1>
      <p className="mb-3 text-sm text-gray-600">
        Where good is happening across the city. Shows anonymous verified activity only — never who
        did a deed or exactly where.
      </p>

      <GeoControls
        period={period}
        onPeriod={setPeriod}
        category={category}
        categories={stats.data?.by_category ?? []}
        onCategory={setCategory}
        layer={layer}
        onLayer={setLayer}
      />

      <div className="mt-3 grid gap-4 lg:grid-cols-[1fr_340px]">
        <div className="h-[70vh] overflow-hidden rounded-lg border border-gray-200 bg-gray-50">
          {areas.isError ? (
            <div className="flex h-full items-center justify-center text-sm text-gray-500">
              The map could not be loaded.
            </div>
          ) : areas.isLoading || !areas.data ? (
            <div className="flex h-full items-center justify-center text-sm text-gray-500">
              Loading map…
            </div>
          ) : (
            <Suspense
              fallback={
                <div className="flex h-full items-center justify-center text-sm text-gray-500">
                  Loading map…
                </div>
              }
            >
              <GeoMap
                areas={areas.data.areas}
                aggregates={aggregates.data?.areas ?? []}
                points={points.data?.points ?? []}
                layer={layer}
                selectedName={selectedName}
                focus={focus}
                onSelectArea={selectArea}
              />
            </Suspense>
          )}
        </div>

        <div className="space-y-4">
          {stats.data && <GeoStats stats={stats.data} />}
          {rankings.data && (
            <AreaRankings board={rankings.data} selectedName={selectedName} onSelect={selectArea} />
          )}
        </div>
      </div>
    </div>
  )
}
