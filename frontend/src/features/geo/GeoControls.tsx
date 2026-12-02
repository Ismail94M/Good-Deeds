/** Filters for the geographic map: time window, category and which layer to show. Changing any
 * of these updates the map, clusters, heatmap, stats and rankings together (docs/M6D-DESIGN.md §4). */

import type { CategoryCount } from './geoApi'

export type LayerKind = 'choropleth' | 'heatmap' | 'scatter'

const PERIODS = [
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
  { value: '365', label: 'Last year' },
  { value: 'all', label: 'All time' },
]

const LAYERS: { value: LayerKind; label: string }[] = [
  { value: 'choropleth', label: 'Areas' },
  { value: 'heatmap', label: 'Heatmap' },
  { value: 'scatter', label: 'Points' },
]

type Props = {
  period: string
  onPeriod: (period: string) => void
  category: string | null
  categories: CategoryCount[]
  onCategory: (category: string | null) => void
  layer: LayerKind
  onLayer: (layer: LayerKind) => void
}

export function GeoControls({
  period,
  onPeriod,
  category,
  categories,
  onCategory,
  layer,
  onLayer,
}: Props) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg bg-white/80 p-3 shadow-sm">
      <label className="flex items-center gap-2 text-sm">
        <span className="text-gray-600">Period</span>
        <select
          aria-label="Time period"
          className="rounded border border-gray-300 px-2 py-1"
          value={period}
          onChange={(e) => onPeriod(e.target.value)}
        >
          {PERIODS.map((p) => (
            <option key={p.value} value={p.value}>
              {p.label}
            </option>
          ))}
        </select>
      </label>

      <label className="flex items-center gap-2 text-sm">
        <span className="text-gray-600">Category</span>
        <select
          aria-label="Deed category"
          className="rounded border border-gray-300 px-2 py-1"
          value={category ?? ''}
          onChange={(e) => onCategory(e.target.value || null)}
        >
          <option value="">All categories</option>
          {categories.map((c) => (
            <option key={c.category} value={c.category}>
              {c.category_label}
            </option>
          ))}
        </select>
      </label>

      <div className="flex items-center gap-1" role="group" aria-label="Map layer">
        {LAYERS.map((l) => (
          <button
            key={l.value}
            type="button"
            aria-pressed={layer === l.value}
            onClick={() => onLayer(l.value)}
            className={`rounded px-3 py-1 text-sm ${
              layer === l.value ? 'bg-brand-600 text-white' : 'bg-gray-100 text-gray-700'
            }`}
          >
            {l.label}
          </button>
        ))}
      </div>
    </div>
  )
}
