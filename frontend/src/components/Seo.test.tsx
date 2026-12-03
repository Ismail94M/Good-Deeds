import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mockApi, renderApp } from '../test/utils'
import { Seo } from './Seo'

function robots(): string | null {
  return document.querySelector('meta[name="robots"]')?.getAttribute('content') ?? null
}

function canonical(): string | null {
  return document.querySelector('link[rel="canonical"]')?.getAttribute('href') ?? null
}

describe('Seo component', () => {
  it('sets the given robots rule and canonical, then resets to noindex on unmount', () => {
    const { unmount } = render(
      <Seo
        title="Test title"
        description="Test description"
        canonicalPath="/impact/bangalore"
        robots="index, follow"
      />,
    )
    expect(robots()).toBe('index, follow')
    expect(canonical()).toMatch(/\/impact\/bangalore$/)
    expect(document.title).toBe('Test title')

    unmount()
    // Privacy-first: once the opted-in page is gone, the default is noindex again.
    expect(robots()).toBe('noindex, follow')
  })
})

describe('public pages are indexable', () => {
  it('welcome page (/) sets index, follow and a canonical of /', async () => {
    mockApi()
    renderApp('/')
    await screen.findByRole('heading', { name: /make kindness visible/i })
    await waitFor(() => expect(robots()).toBe('index, follow'))
    expect(canonical()).toMatch(/\/$/)
    expect(document.title).toMatch(/good deeds/i)
  })

  it('guidelines page (/guidelines) sets index, follow', async () => {
    mockApi()
    renderApp('/guidelines')
    await screen.findByRole('heading', { name: /community guidelines/i })
    await waitFor(() => expect(robots()).toBe('index, follow'))
    expect(canonical()).toMatch(/\/guidelines$/)
  })
})

describe('private pages are not indexable', () => {
  it('a page without <Seo> (login) never opts into indexing', async () => {
    mockApi()
    renderApp('/login')
    await screen.findByRole('button', { name: /sign in/i })
    expect(robots()).not.toBe('index, follow')
  })
})

describe('static index.html default', () => {
  it('ships a noindex, follow default so private routes stay out of the index', () => {
    const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf-8')
    expect(html).toContain('<meta name="robots" content="noindex, follow" />')
  })
})
