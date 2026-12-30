// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'

// The page and the manifest as shipped. A relative manifest link resolves
// under whatever page the farmer opened first, so a cold start from a shared
// sign-up link or a notification deep link found no manifest at all: no
// install prompt, no standalone window, no icon on the home screen.
const HTML = import.meta.glob('../../index.html', { eager: true, query: '?raw', import: 'default' }) as Record<string, string>
const MANIFEST = import.meta.glob('../../public/manifest.webmanifest', {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

const html = Object.values(HTML)[0]
const manifest = JSON.parse(Object.values(MANIFEST)[0]) as {
  start_url: string; scope: string; icons: { src: string }[]
}

describe('the installable app', () => {
  it('links its manifest from the site root, so a deep link finds it', () => {
    const href = /<link rel="manifest" href="([^"]+)"/.exec(html)?.[1]
    expect(href).toBe('/manifest.webmanifest')
  })

  it('starts, scopes and draws its icons from absolute paths', () => {
    expect(manifest.start_url).toBe('/app')
    expect(manifest.scope).toBe('/')
    for (const icon of manifest.icons) expect(icon.src.startsWith('/')).toBe(true)
  })
})
