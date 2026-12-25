// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import { densityGrid, shade } from './density'

describe('the density layer counts cases into squares', () => {
  it('puts cases a few hundred metres apart in one square and a far one in another', () => {
    const cells = densityGrid([
      { lat: 21.162, lon: 79.651, status: 'confirmed' },
      { lat: 21.165, lon: 79.655, status: 'suspected' },
      { lat: 21.169, lon: 79.659, status: 'awaiting_expert' },
      { lat: 20.01, lon: 73.79, status: 'confirmed' },
    ])
    expect(cells.map((c) => c.count)).toEqual([3, 1])
    expect(cells[0].confirmed).toBe(1)
    const [[s, w], [n, e]] = cells[0].bounds
    expect(s).toBeLessThanOrEqual(21.162)
    expect(n).toBeGreaterThan(21.169)
    expect(w).toBeLessThanOrEqual(79.651)
    expect(e).toBeGreaterThan(79.659)
  })

  it('leaves out a case with no position rather than drawing it at 0, 0', () => {
    expect(densityGrid([{ lat: Number.NaN, lon: 79, status: 'confirmed' }])).toEqual([])
  })

  it('never shades a square with one case so faintly that it disappears', () => {
    expect(shade(1, 40)).toBeGreaterThan(0.15)
    expect(shade(40, 40)).toBeGreaterThan(shade(1, 40))
  })
})
