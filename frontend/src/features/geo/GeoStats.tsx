/** The statistics panel beside the map (docs/M6D-DESIGN.md §5): totals, active areas, change over
 * time, the most-active areas and the category split. Aggregate counts over verified, publicly
 * listed deeds — no identities. */

import type { Stats } from './geoApi'

function Change({ value }: { value: number | null }) {
  if (value === null) return null
  const up = value >= 0
  return (
    <span className={up ? 'text-emerald-600' : 'text-rose-600'}>
      {up ? '▲' : '▼'} {Math.abs(value)} vs. previous period
    </span>
  )
}

export function GeoStats({ stats }: { stats: Stats }) {
  const maxCategory = Math.max(1, ...stats.by_category.map((c) => c.deed_count))
  return (
    <div className="space-y-4 rounded-lg bg-white p-4 shadow-sm">
      <div>
        <div className="text-3xl font-semibold">{stats.total.toLocaleString()}</div>
        <div className="text-sm text-gray-600">verified good deeds</div>
        <div className="mt-1 text-sm">
          <Change value={stats.change} />
        </div>
      </div>

      <div className="text-sm text-gray-700">
        <span className="font-medium">{stats.active_areas}</span> active areas
      </div>

      {stats.most_active.length > 0 && (
        <div>
          <div className="mb-1 text-sm font-medium text-gray-700">Most active areas</div>
          <ol className="space-y-1 text-sm">
            {stats.most_active.map((a, i) => (
              <li key={a.area_id ?? `x${i}`} className="flex justify-between">
                <span>
                  {i + 1}. {a.area_name}
                </span>
                <span className="tabular-nums text-gray-600">{a.deed_count}</span>
              </li>
            ))}
          </ol>
        </div>
      )}

      {stats.by_category.length > 0 && (
        <div>
          <div className="mb-1 text-sm font-medium text-gray-700">By category</div>
          <ul className="space-y-1 text-sm">
            {stats.by_category.map((c) => (
              <li key={c.category}>
                <div className="flex justify-between">
                  <span>{c.category_label}</span>
                  <span className="tabular-nums text-gray-600">{c.deed_count}</span>
                </div>
                <div className="h-1.5 rounded bg-gray-100">
                  <div
                    className="h-1.5 rounded bg-emerald-500"
                    style={{ width: `${(c.deed_count / maxCategory) * 100}%` }}
                  />
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
