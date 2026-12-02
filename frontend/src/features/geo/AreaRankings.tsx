/** The area-vs-area ranking panel (docs/M6D-DESIGN.md §10): "which area is doing the most good?"
 * Fair composite, never raw counts. Aggregate only — area names, counts and a score, never
 * contributor identities. Selecting a row focuses that area on the map; the map's selection
 * highlights the matching row. */

import type { AreaRankingBoard } from './geoApi'

function rankChange(change: number | null) {
  if (change === null) return <span className="text-gray-400">new</span>
  if (change === 0) return <span className="text-gray-400">—</span>
  const up = change > 0
  return (
    <span className={up ? 'text-emerald-600' : 'text-rose-600'}>
      {up ? '▲' : '▼'}
      {Math.abs(change)}
    </span>
  )
}

type Props = {
  board: AreaRankingBoard
  selectedName: string | null
  onSelect: (areaName: string) => void
}

export function AreaRankings({ board, selectedName, onSelect }: Props) {
  return (
    <div className="rounded-lg bg-white p-4 shadow-sm">
      <h2 className="text-sm font-semibold text-gray-800">Which area is doing the most good?</h2>
      <p className="mb-2 text-xs text-gray-500">
        Areas in {board.parent_name}, ranked fairly (volume, impact, contributors and consistency —
        not raw counts).
      </p>
      {board.items.length === 0 ? (
        <p className="text-sm text-gray-500">Not enough activity yet to rank areas.</p>
      ) : (
        <ol className="space-y-1">
          {board.items.map((row) => {
            const selected = row.area_name === selectedName
            return (
              <li key={row.area_code}>
                <button
                  type="button"
                  onClick={() => onSelect(row.area_name)}
                  aria-pressed={selected}
                  className={`flex w-full items-center gap-3 rounded px-2 py-1 text-left text-sm ${
                    selected ? 'bg-emerald-50 ring-1 ring-emerald-300' : 'hover:bg-gray-50'
                  }`}
                >
                  <span className="w-8 tabular-nums font-semibold text-gray-700">
                    {row.shared ? `=${row.rank}` : `#${row.rank}`}
                  </span>
                  <span className="flex-1 truncate">{row.area_name}</span>
                  <span className="w-6 text-right text-xs">{rankChange(row.change)}</span>
                  <span className="w-14 text-right text-xs text-gray-500">{row.deeds} deeds</span>
                  <span className="w-16 text-right text-xs text-gray-500">
                    {row.contributors} people
                  </span>
                </button>
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
