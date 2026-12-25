// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** The village at a point, asked from the farmer's own browser.
 *
 *  BigDataCloud's free reverse geocoder is a client-side service: its terms
 *  are for a visitor's browser asking about where the visitor is, not for a
 *  server asking on behalf of everyone who signs up. So the browser asks, and
 *  hands the server only the names, to be matched to the Government's list
 *  (backend app/geo.py). When this gets nothing the server asks OpenStreetMap
 *  itself, within that service's own rules.
 *
 *  Either way the point goes out rounded to three decimals, about 110 m: a
 *  village, not the farmer's doorstep. The exact spot stays on our server.
 */

export const BIGDATACLOUD_URL = 'https://api.bigdatacloud.net/data/reverse-geocode-client'
const TIMEOUT_MS = 8000

export interface FoundPlace {
  state: string | null
  district: string | null
  village: string | null
}

/** A point as far as anyone outside AnnRakshak needs it. */
export const coarse = (x: number) => Math.round(x * 1000) / 1000

interface BdcAdmin { adminLevel?: number; name?: string }
interface BdcAnswer {
  countryCode?: string
  principalSubdivision?: string
  city?: string
  locality?: string
  localityInfo?: { administrative?: BdcAdmin[] }
}

/** BigDataCloud's answer in our terms, or null outside India or on any failure. */
export function readBigDataCloud(j: BdcAnswer): FoundPlace | null {
  if (j.countryCode !== 'IN') return null
  const admin = new Map((j.localityInfo?.administrative ?? []).map((a) => [a.adminLevel, a.name]))
  const place = {
    state: j.principalSubdivision || admin.get(4) || null,
    district: admin.get(5) || j.city || null,
    village: j.locality || j.city || null,
  }
  return place.state || place.district || place.village ? place : null
}

export async function lookUpPlace(lat: number, lon: number): Promise<FoundPlace | null> {
  const url = `${BIGDATACLOUD_URL}?latitude=${coarse(lat)}&longitude=${coarse(lon)}&localityLanguage=en`
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS), credentials: 'omit', referrerPolicy: 'no-referrer' })
    return r.ok ? readBigDataCloud(await r.json() as BdcAnswer) : null
  } catch {
    return null  // the server asks OpenStreetMap instead; failing that, the farmer types it
  }
}
