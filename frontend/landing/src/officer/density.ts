// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** The map's density layer: cases counted into squares of the map.
 *
 *  A district with a few hundred cases drew a few hundred pins on top of one
 *  another, and an outbreak became an unreadable cloud. Counted into squares
 *  of about ten kilometres, the same cases read as where it is worst. The
 *  squares follow latitude and longitude so the same case always lands in the
 *  same square, whichever filter is on. */
export interface DensityCell {
  /** South-west corner and north-east corner, for a rectangle on the map. */
  bounds: [[number, number], [number, number]]
  center: [number, number]
  count: number
  /** Of those, how many an expert confirmed. */
  confirmed: number
}

/** About 11 km north to south anywhere in India; narrower east to west in the
 *  north, which the eye does not notice at district scale. */
export const CELL_DEG = 0.1

export function densityGrid(
  points: { lat: number; lon: number; status: string }[],
  cell = CELL_DEG,
): DensityCell[] {
  const cells = new Map<string, DensityCell>()
  for (const p of points) {
    if (!Number.isFinite(p.lat) || !Number.isFinite(p.lon)) continue
    const i = Math.floor(p.lat / cell)
    const j = Math.floor(p.lon / cell)
    const key = `${i}:${j}`
    let c = cells.get(key)
    if (!c) {
      const s = i * cell
      const w = j * cell
      c = { bounds: [[s, w], [s + cell, w + cell]], center: [s + cell / 2, w + cell / 2], count: 0, confirmed: 0 }
      cells.set(key, c)
    }
    c.count += 1
    if (p.status === 'confirmed') c.confirmed += 1
  }
  return [...cells.values()].sort((a, b) => b.count - a.count)
}

/** How strongly a square is shaded: by its share of the busiest square, never
 *  so faint that a single case disappears. */
export const shade = (count: number, busiest: number) => 0.18 + 0.6 * (count / Math.max(1, busiest))
