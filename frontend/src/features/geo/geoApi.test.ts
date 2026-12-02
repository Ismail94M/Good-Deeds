import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/utils'
import { geoApi } from './geoApi'

describe('geoApi', () => {
  it('sends period and category to the aggregates endpoint', async () => {
    const m = mockApi({
      'GET /geo/aggregates': { body: { period: '30', category: 'animals', total: 0, areas: [] } },
    })
    await geoApi.aggregates({ period: '30', category: 'animals' })
    const [req] = m.calls('GET /geo/aggregates')
    expect(req.query.get('period')).toBe('30')
    expect(req.query.get('category')).toBe('animals')
  })

  it('omits a null category', async () => {
    const m = mockApi({ 'GET /geo/points': { body: { period: '7', category: null, points: [] } } })
    await geoApi.points({ period: '7', category: null })
    const [req] = m.calls('GET /geo/points')
    expect(req.query.get('period')).toBe('7')
    expect(req.query.has('category')).toBe(false)
  })

  it('calls the anonymous area-ranking endpoint', async () => {
    const m = mockApi({
      'GET /leaderboards/areas': {
        body: {
          parent_code: 'IN-KA-BLR',
          parent_name: 'Bangalore',
          level: 'ward',
          period: '30',
          items: [],
        },
      },
    })
    await geoApi.areaRankings({ period: '30' })
    expect(m.calls('GET /leaderboards/areas')).toHaveLength(1)
  })
})
