import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { mockApi } from '../../test/utils'
import { GeoMapPage } from './GeoMapPage'

// The MapLibre map needs WebGL, which jsdom lacks; stub it so we can test the data-driven page.
vi.mock('./GeoMap', () => ({
  GeoMap: (props: { points: unknown[] }) => (
    <div data-testid="geo-map" data-points={props.points.length} />
  ),
}))

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <GeoMapPage />
    </QueryClientProvider>,
  )
}

function setup() {
  return mockApi({
    'GET /geo/areas': {
      body: {
        areas: [
          {
            id: 1,
            name: 'Koramangala',
            boundary: { type: 'Polygon', coordinates: [] },
            centroid: [77.6, 12.9],
          },
        ],
      },
    },
    'GET /geo/aggregates': {
      body: {
        period: '30',
        category: null,
        total: 10,
        areas: [{ area_id: 1, area_name: 'Koramangala', deed_count: 10 }],
      },
    },
    'GET /geo/points': { body: { period: '30', category: null, points: [] } },
    'GET /geo/stats': {
      body: {
        period: '30',
        total: 10,
        active_areas: 1,
        most_active: [{ area_id: 1, area_name: 'Koramangala', deed_count: 10 }],
        by_category: [{ category: 'animals', category_label: 'Animals', deed_count: 10 }],
        previous_total: 5,
        change: 5,
      },
    },
    'GET /leaderboards/areas': {
      body: {
        parent_code: 'IN-KA-BLR',
        parent_name: 'Bangalore',
        level: 'ward',
        period: '30',
        items: [
          {
            rank: 1,
            shared: false,
            area_name: 'Koramangala',
            area_code: 'IN-KA-BLR-KOR',
            score: 5,
            deeds: 10,
            contributors: 4,
            impact: 50,
            active_days: 5,
            change: null,
          },
        ],
      },
    },
  })
}

describe('GeoMapPage', () => {
  it('shows the map, stats and the anonymous area ranking', async () => {
    setup()
    renderPage()
    expect(await screen.findByText('Good deeds map')).toBeInTheDocument()
    expect(await screen.findByTestId('geo-map')).toBeInTheDocument()
    expect(await screen.findByText('verified good deeds')).toBeInTheDocument()
    expect(await screen.findByText('Which area is doing the most good?')).toBeInTheDocument()
    // Anonymity: no contributor identity anywhere in the page.
    expect(document.body.textContent).not.toMatch(/user_id|handle|avatar/i)
  })

  it('refetches aggregates when the period changes', async () => {
    const m = setup()
    renderPage()
    await screen.findByTestId('geo-map')
    await userEvent.selectOptions(screen.getByLabelText('Time period'), '7')
    await waitFor(() => {
      expect(m.calls('GET /geo/aggregates').some((r) => r.query.get('period') === '7')).toBe(true)
    })
  })
})
