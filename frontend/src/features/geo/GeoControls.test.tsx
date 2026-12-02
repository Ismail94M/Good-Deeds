import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { GeoControls } from './GeoControls'

const categories = [{ category: 'animals', category_label: 'Animals', deed_count: 3 }]

describe('GeoControls', () => {
  it('reports period, category and layer changes', async () => {
    const onPeriod = vi.fn()
    const onCategory = vi.fn()
    const onLayer = vi.fn()
    render(
      <GeoControls
        period="30"
        onPeriod={onPeriod}
        category={null}
        categories={categories}
        onCategory={onCategory}
        layer="choropleth"
        onLayer={onLayer}
      />,
    )

    await userEvent.selectOptions(screen.getByLabelText('Time period'), '7')
    expect(onPeriod).toHaveBeenCalledWith('7')

    await userEvent.selectOptions(screen.getByLabelText('Deed category'), 'animals')
    expect(onCategory).toHaveBeenCalledWith('animals')

    await userEvent.click(screen.getByRole('button', { name: 'Points' }))
    expect(onLayer).toHaveBeenCalledWith('scatter')
  })
})
