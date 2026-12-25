// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { prefersLessMotion, scrollBehavior } from './motion'

// Looping motion on the farmer's screens — dots that bounce, badges that
// pulse, a conversation that glides — is held back for anyone whose phone
// asks for less motion. A new screen that forgets is caught here.
const SOURCES = import.meta.glob('../{farmer,krishi,officer,expert}/**/*.tsx', {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

function phoneWants(reduce: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true, writable: true,
    value: (q: string) => ({ matches: reduce && q.includes('reduce'), media: q, addEventListener() {}, removeEventListener() {} }),
  })
}

describe('less motion, where it is asked for', () => {
  it('jumps instead of gliding when the phone asks for less motion', () => {
    phoneWants(true)
    expect(prefersLessMotion()).toBe(true)
    expect(scrollBehavior()).toBe('auto')
    phoneWants(false)
    expect(scrollBehavior()).toBe('smooth')
  })

  it('loops no animation on a farmer or officer screen without motion-safe', () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(20)
    const bare = Object.entries(SOURCES).flatMap(([path, src]) =>
      [...src.matchAll(/(^|[\s'"`])(animate-(?:pulse|bounce|ping|\[(?:pulse|bounce|ping)))\b/g)].map(() => path))
    expect(bare).toEqual([])
  })

  it('never hard-codes a smooth scroll', () => {
    const smooth = Object.entries(SOURCES).filter(([, src]) => /behavior:\s*'smooth'/.test(src)).map(([p]) => p)
    expect(smooth).toEqual([])
  })
})
