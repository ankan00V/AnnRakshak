// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import { OSM_CREDIT, OSM_TILES, mapTiles } from './tiles'

describe('mapTiles', () => {
  it('falls back to OpenStreetMap when the build argument was left empty', () => {
    // docker-compose.yml passes ${VITE_MAP_TILE_URL:-}: unset in .env is "", not undefined.
    expect(mapTiles({ VITE_MAP_TILE_URL: '', VITE_MAP_TILE_ATTRIBUTION: '' })).toEqual({ url: OSM_TILES, attribution: OSM_CREDIT })
    expect(mapTiles({})).toEqual({ url: OSM_TILES, attribution: OSM_CREDIT })
  })

  it("uses the configured tile server with that provider's credit", () => {
    const url = 'https://tiles.example.in/{z}/{x}/{y}.png'
    expect(mapTiles({ VITE_MAP_TILE_URL: url, VITE_MAP_TILE_ATTRIBUTION: '&copy; Example' }))
      .toEqual({ url, attribution: '&copy; Example' })
  })

  it('keeps the OpenStreetMap credit when another provider names none', () => {
    expect(mapTiles({ VITE_MAP_TILE_URL: 'https://tiles.example.in/{z}/{x}/{y}.png' }).attribution).toBe(OSM_CREDIT)
  })
})
