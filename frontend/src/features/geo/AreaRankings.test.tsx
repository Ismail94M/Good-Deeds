import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AreaRankings } from './AreaRankings'
import type { AreaRankingBoard } from './geoApi'

const board: AreaRankingBoard = {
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
      score: 5.2,
      deeds: 12,
      contributors: 8,
      impact: 120,
      active_days: 6,
      change: 2,
    },
  ],
}

describe('AreaRankings', () => {
  it('renders the anonymous ranking and reports a selection', async () => {
    const onSelect = vi.fn()
    render(<AreaRankings board={board} selectedName={null} onSelect={onSelect} />)

    expect(screen.getByText('Which area is doing the most good?')).toBeInTheDocument()
    expect(screen.getByText('Koramangala')).toBeInTheDocument()
    expect(screen.getByText('#1')).toBeInTheDocument()
    expect(screen.getByText('12 deeds')).toBeInTheDocument()
    expect(screen.getByText('8 people')).toBeInTheDocument()

    await userEvent.click(screen.getByText('Koramangala'))
    expect(onSelect).toHaveBeenCalledWith('Koramangala')
  })

  it('shows a message when no area qualifies', () => {
    render(<AreaRankings board={{ ...board, items: [] }} selectedName={null} onSelect={vi.fn()} />)
    expect(screen.getByText(/not enough activity/i)).toBeInTheDocument()
  })
})
