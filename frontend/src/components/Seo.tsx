/**
 * Per-route SEO + indexing control for the SPA (docs/SEO-DESIGN.md §4). A page renders <Seo …/>
 * to set its title, description, canonical, Open Graph tags and robots rule. index.html ships a
 * default `noindex, follow`, and this component resets robots back to `noindex, follow` when the
 * page unmounts — so only the handful of public pages that opt in with `robots="index, follow"`
 * are ever indexable, and every private page stays out of the index even after client-side
 * navigation. Modern Googlebot/Bingbot render JS, so they see these tags; the data-driven impact
 * page is additionally server-rendered by the backend for crawlers that don't.
 */

import { useEffect } from 'react'

const DEFAULT_ROBOTS = 'noindex, follow'

type SeoProps = {
  title: string
  description: string
  /** Path for the canonical URL; resolved against the current origin. */
  canonicalPath: string
  robots?: string
  /** Optional JSON-LD (object or array) injected as application/ld+json. */
  jsonLd?: unknown
}

function setMeta(attr: 'name' | 'property', key: string, content: string): () => void {
  const selector = `meta[${attr}="${key}"]`
  let el = document.head.querySelector<HTMLMetaElement>(selector)
  const created = !el
  const previous = el?.getAttribute('content') ?? null
  if (!el) {
    el = document.createElement('meta')
    el.setAttribute(attr, key)
    document.head.appendChild(el)
  }
  el.setAttribute('content', content)
  return () => {
    if (created) el.remove()
    else if (previous !== null) el.setAttribute('content', previous)
  }
}

export function Seo({
  title,
  description,
  canonicalPath,
  robots = 'index, follow',
  jsonLd,
}: SeoProps) {
  const ld = jsonLd ? JSON.stringify(jsonLd) : null
  useEffect(() => {
    const url = window.location.origin + canonicalPath
    const previousTitle = document.title
    document.title = title

    const restores = [
      setMeta('name', 'description', description),
      setMeta('property', 'og:title', title),
      setMeta('property', 'og:description', description),
      setMeta('property', 'og:url', url),
    ]

    // robots: force the page's rule, then always fall back to the safe default on unmount.
    let robotsEl = document.head.querySelector<HTMLMetaElement>('meta[name="robots"]')
    if (!robotsEl) {
      robotsEl = document.createElement('meta')
      robotsEl.setAttribute('name', 'robots')
      document.head.appendChild(robotsEl)
    }
    robotsEl.setAttribute('content', robots)

    let canonical = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]')
    const createdCanonical = !canonical
    const previousHref = canonical?.getAttribute('href') ?? null
    if (!canonical) {
      canonical = document.createElement('link')
      canonical.setAttribute('rel', 'canonical')
      document.head.appendChild(canonical)
    }
    canonical.setAttribute('href', url)

    let ldScript: HTMLScriptElement | null = null
    if (ld) {
      ldScript = document.createElement('script')
      ldScript.type = 'application/ld+json'
      ldScript.textContent = ld
      document.head.appendChild(ldScript)
    }

    return () => {
      document.title = previousTitle
      for (const restore of restores) restore()
      robotsEl.setAttribute('content', DEFAULT_ROBOTS)
      if (createdCanonical) canonical.remove()
      else if (previousHref !== null) canonical.setAttribute('href', previousHref)
      ldScript?.remove()
    }
  }, [title, description, canonicalPath, robots, ld])

  return null
}
