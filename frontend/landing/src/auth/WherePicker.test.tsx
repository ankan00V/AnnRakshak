// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { clearCache } from '../lib/hooks'
import { BIGDATACLOUD_URL, coarse, readBigDataCloud } from '../lib/geocode'
import { makeT } from '../lib/i18n'
import { FarmerProvider } from '../farmer/FarmerContext'
import WherePicker, { type Where } from './WherePicker'

// The phone's own fix is the farmer's doorstep. Finding the village's name
// asks someone else, so: the screen says who before the button is pressed,
// BigDataCloud is asked by this browser (its free service is a client-side
// one), only the village area leaves the phone, and an OpenStreetMap answer
// is credited where it is shown.
const t = makeT('en')
const whereAmI = vi.fn()

vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      places: async () => ({ states: [{ name: 'Maharashtra', districts: [{ name: 'Bhandara', local: null }] }] }),
      whereAmI: (...a: unknown[]) => whereAmI(...a),
      findPlace: async () => ({ results: [] }),
    },
  }
})

const blank: Where = { state: '', district: '', village: '', taluka: '', lat: null, lon: null, fromGps: false }

function Harness() {
  const [where, setWhere] = useState<Where>(blank)
  return <FarmerProvider><WherePicker value={where} onChange={setWhere} /></FarmerProvider>
}

const fetchMock = vi.fn()

beforeEach(() => {
  clearCache()
  whereAmI.mockReset()
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: { getCurrentPosition: (ok: PositionCallback) =>
      ok({ coords: { latitude: 21.1734567, longitude: 79.6512345 } } as GeolocationPosition) },
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('finding the village from the phone', () => {
  it('says who is asked before the button is pressed, and asks nobody until then', async () => {
    render(<Harness />)
    expect(await screen.findByText(t('authLocationNotice'))).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(whereAmI).not.toHaveBeenCalled()
  })

  it('asks BigDataCloud from this browser with the village area only, and lets the server match the names', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({
      countryCode: 'IN', principalSubdivision: 'Maharashtra', locality: 'Sakoli',
      localityInfo: { administrative: [{ adminLevel: 5, name: 'Bhandara' }] },
    }), { status: 200 }))
    whereAmI.mockResolvedValue({ state: 'Maharashtra', district: 'Bhandara', village: 'Sakoli', source: 'bigdatacloud' })
    render(<Harness />)
    await userEvent.click(await screen.findByRole('button', { name: t('authUseLocation') }))

    const url = new URL(fetchMock.mock.calls[0][0] as string)
    expect(`${url.origin}${url.pathname}`).toBe(BIGDATACLOUD_URL)
    expect(url.searchParams.get('latitude')).toBe('21.173')
    expect(url.searchParams.get('longitude')).toBe('79.651')
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'omit' })
    expect(whereAmI).toHaveBeenCalledWith(21.1734567, 79.6512345,
      { state: 'Maharashtra', district: 'Bhandara', village: 'Sakoli' })
    expect(await screen.findByDisplayValue('Sakoli')).toBeInTheDocument()
    expect(screen.queryByText('OpenStreetMap')).not.toBeInTheDocument()
  })

  it('credits OpenStreetMap when its data named the place', async () => {
    fetchMock.mockRejectedValue(new TypeError('blocked'))
    whereAmI.mockResolvedValue({ state: 'Maharashtra', district: 'Bhandara', village: 'Sakoli', source: 'osm' })
    render(<Harness />)
    await userEvent.click(await screen.findByRole('button', { name: t('authUseLocation') }))
    await waitFor(() => expect(whereAmI).toHaveBeenCalledWith(21.1734567, 79.6512345, null))
    expect(await screen.findByRole('link', { name: 'OpenStreetMap' }))
      .toHaveAttribute('href', 'https://www.openstreetmap.org/copyright')
  })
})

describe('reading BigDataCloud', () => {
  it('rounds a point to about 110 m', () => {
    expect(coarse(21.1734567)).toBe(21.173)
    expect(coarse(-0.0004)).toBe(-0)
  })

  it('takes nothing outside India', () => {
    expect(readBigDataCloud({ countryCode: 'NP', principalSubdivision: 'Bagmati' })).toBeNull()
  })

  it('falls back from the subdivision to the admin levels', () => {
    expect(readBigDataCloud({ countryCode: 'IN', city: 'Nagpur',
      localityInfo: { administrative: [{ adminLevel: 4, name: 'Maharashtra' }] } }))
      .toEqual({ state: 'Maharashtra', district: 'Nagpur', village: 'Nagpur' })
  })
})

describe('whether the phone is in the field', () => {
  // Most people sign up at home, and that spot was kept as the field for good.
  it('is asked once the spot is found, and is no until the farmer says yes', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }))
    whereAmI.mockResolvedValue({ state: 'Maharashtra', district: 'Bhandara', village: 'Sakoli', source: 'osm' })
    let now: Where = blank
    function Asks() {
      const [where, setWhere] = useState<Where>(blank)
      return <FarmerProvider><WherePicker value={where} onChange={(w) => { now = w; setWhere(w) }} askInField /></FarmerProvider>
    }
    render(<Asks />)
    expect(screen.queryByText(t('locConfirmTitle'))).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: t('authUseLocation') }))
    expect(await screen.findByText(t('locConfirmTitle'))).toBeInTheDocument()
    expect(now.fromGps && now.inField === true).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: t('locConfirmYes') }))
    expect(now.inField).toBe(true)
  })
})
