// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Where the officers' map gets its tiles, and the credit those tiles ask for.
 *
 *  OSM's public tiles are fine for demos; production sets VITE_MAP_TILE_URL,
 *  which the Dockerfile takes as a build argument from docker-compose.yml.
 *  `||`, not `??`: a build argument left unset arrives as an empty string, and
 *  an empty tile URL is a grey map rather than the fallback. */

export const OSM_TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
export const OSM_CREDIT = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

type TileEnv = { VITE_MAP_TILE_URL?: string; VITE_MAP_TILE_ATTRIBUTION?: string }

export function mapTiles(env: TileEnv): { url: string; attribution: string } {
  const url = env.VITE_MAP_TILE_URL?.trim() || OSM_TILES
  // Another provider's tiles carry that provider's credit, which its terms ask
  // for; most are drawn from OpenStreetMap data, so its credit is the floor.
  const attribution = url === OSM_TILES ? OSM_CREDIT : (env.VITE_MAP_TILE_ATTRIBUTION?.trim() || OSM_CREDIT)
  return { url, attribution }
}
