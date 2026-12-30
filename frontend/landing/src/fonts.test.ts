// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'

// Android ships Noto Sans for every Indian script this app writes in. A face
// that goes straight to its url() spends ~120 KB of a farmer's 2G on a font
// the phone already has, and reflows the text when it lands.
const CSS = Object.values(import.meta.glob('./fonts.css', { eager: true, query: '?raw', import: 'default' }))[0] as string
const SCRIPTS = ['Bengali', 'Devanagari', 'Gujarati', 'Gurmukhi', 'Kannada', 'Malayalam', 'Oriya', 'Tamil', 'Telugu']

const faces = [...CSS.matchAll(/@font-face \{([^}]+)\}/g)].map((m) => m[1])
const family = (f: string) => /font-family: '([^']+)'/.exec(f)?.[1]
const src = (f: string) => /src: ([^;]+);/.exec(f)?.[1] ?? ''

describe('the Indian-script fonts', () => {
  it.each(SCRIPTS)('Noto Sans %s is taken from the phone before it is downloaded', (script) => {
    const own = faces.filter((f) => family(f) === `Noto Sans ${script}` && src(f).includes(`-${script.toLowerCase()}.woff2`))
    expect(own.length).toBe(2) // regular and bold
    for (const f of own) {
      expect(src(f).startsWith('local(')).toBe(true)
      expect(src(f).indexOf('local(')).toBeLessThan(src(f).indexOf('url('))
    }
    const bold = own.find((f) => /font-weight: 600/.test(f))!
    expect(src(bold)).toContain(`local('Noto Sans ${script} Bold')`)
  })
})
