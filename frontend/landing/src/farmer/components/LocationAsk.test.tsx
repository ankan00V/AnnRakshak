// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ApiError } from '../../api/client'
import type { Farm } from '../../api/types'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import LocationAsk from './LocationAsk'

// The phone's position is the field's only when the farmer is standing in it.
// Saved on its own, a field moved to the farmer's house or the market for good.
const t = makeT('en')
const setFarmLocation = vi.fn()

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, setFarmLocation: (...a: unknown[]) => setFarmLocation(...a) } }
})

const farm = { id: 7, district: 'Bhandara', location_source: 'district', is_demo: false } as Farm

function phoneAt(lat: number, lon: number) {
  const getCurrentPosition = vi.fn((ok: PositionCallback) =>
    ok({ coords: { latitude: lat, longitude: lon } } as GeolocationPosition))
  Object.defineProperty(navigator, 'geolocation', { value: { getCurrentPosition }, configurable: true })
  Object.defineProperty(navigator, 'permissions', {
    value: { query: async () => ({ state: 'granted' }) }, configurable: true,
  })
  return getCurrentPosition
}

function open(onUpdated = vi.fn()) {
  render(<FarmerProvider><LocationAsk farm={farm} onUpdated={onUpdated} /></FarmerProvider>)
  return onUpdated
}

beforeEach(() => setFarmLocation.mockReset())

describe('the field\'s location', () => {
  it('is never taken on its own, even where the browser already allows it', async () => {
    const where = phoneAt(21.2, 79.7)
    open()
    await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
    expect(where).not.toHaveBeenCalled()
    expect(setFarmLocation).not.toHaveBeenCalled()
  })

  it('asks whether the farmer is standing in the field before saving it', async () => {
    phoneAt(21.2, 79.7)
    setFarmLocation.mockResolvedValue({ ...farm, location_source: 'gps' })
    const updated = open()
    await userEvent.click(screen.getByRole('button', { name: t('locAskCta') }))
    expect(screen.getByText(t('locConfirmTitle'))).toBeInTheDocument()
    expect(setFarmLocation).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: t('locConfirmYes') }))
    expect(setFarmLocation).toHaveBeenCalledWith(7, 21.2, 79.7, false)
    expect(updated).toHaveBeenCalled()
  })

  it('saves nothing when the farmer is somewhere else', async () => {
    phoneAt(21.2, 79.7)
    open()
    await userEvent.click(screen.getByRole('button', { name: t('locAskCta') }))
    await userEvent.click(screen.getByRole('button', { name: t('locConfirmNo') }))
    expect(setFarmLocation).not.toHaveBeenCalled()
    expect(screen.getByText(t('locAskStanding'))).toBeInTheDocument()
  })

  it('says how far a spot outside the district is before moving the field there', async () => {
    phoneAt(19.0, 73.0)
    setFarmLocation.mockRejectedValueOnce(new ApiError(409, 'far_from_district', undefined, 'far_from_district',
      { code: 'far_from_district', km: 640, district: 'Bhandara' }))
    open()
    await userEvent.click(screen.getByRole('button', { name: t('locAskCta') }))
    await userEvent.click(screen.getByRole('button', { name: t('locConfirmYes') }))
    expect(await screen.findByText(t('locFarTitle').replace('{km}', '640').replace('{district}', 'Bhandara'))).toBeInTheDocument()
  })

  it('remembers "not now" for a week rather than asking on every visit', async () => {
    phoneAt(21.2, 79.7)
    open()
    await userEvent.click(screen.getByRole('button', { name: t('locAskLater') }))
    expect(screen.queryByText(t('locAskTitle'))).not.toBeInTheDocument()
    open()
    expect(screen.queryByText(t('locAskTitle'))).not.toBeInTheDocument()
  })
})
