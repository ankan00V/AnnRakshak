// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { makeT } from '../../lib/i18n'
import { MemoryRouter } from 'react-router-dom'
import type { Farm, Home, WeatherView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import Weather from './Weather'

// The month's rain against the IMD normal was worked out on every visit to the
// home screen and shown on none.
const day = { on: '2026-08-03', code: 61, tmin: 24, tmax: 31, rain: 4, prob: 60, sunrise: null, sunset: null }
const view = {
  stale: false, fetched_at: '2026-08-03T06:00:00', source: { forecast: 'test' }, advisories: [], watch_for: [], seasonal: [], hourly: [],
  daily: [day], location: { district: 'Bhandara' }, crop: { name: 'Rice' }, water: { available: false },
  spray: { now: null, windows: [], reasons_text: null }, soil: null, sat_rain: null,
  current: { temp: 28, code: 61, feels: null, rh: 90, prob_3h: 60, wind: 8, wdir: null, is_day: 1 },
}
let rain: unknown = null
let water: unknown = { available: false }
const logWatering = vi.fn()
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api,
    farms: async () => [{ id: 7 }] as Farm[],
    weather: async () => ({ ...view, water }) as unknown as WeatherView,
    logWatering: (...a: unknown[]) => logWatering(...a),
    home: async () => ({ problems: [], rain_context: rain }) as unknown as Home,
    satellite: async () => ({ available: false }),
  } }
})
beforeEach(() => { clearCache(); localStorage.clear(); localStorage.setItem('ar.farm', '7') })

const show = () => render(<MemoryRouter><FarmerProvider><Weather /></FarmerProvider></MemoryRouter>)

describe('the weather screen', () => {
  it('sets the month so far beside the normal, and says whose normal', async () => {
    rain = { text: 'August so far: 12 mm of rain vs 40 mm normal to date for Vidarbha (-70%).', observed_mm: 12 }
    show()
    const line = (await screen.findByText(/12 mm of rain vs 40 mm normal/)).closest('p')
    expect(line).toHaveTextContent('IMD 1901–2015')
  })
  it('says nothing about it when the rain could not be read', async () => {
    rain = { text: undefined, observed_mm: null }
    show()
    expect(await screen.findByText('Bhandara')).toBeInTheDocument()
    expect(screen.queryByText('IMD 1901–2015')).not.toBeInTheDocument()
  })
})

describe('watering, which the weather cannot know', () => {
  const t = makeT('en')
  const thirsty = { available: true, verdict: 'irrigate', etc_week: 38, eff_rain_week: 0, deficit: 38, can_water: true, watered_today: false }

  it('is said in one tap, and the panel then says so with a way back', async () => {
    water = thirsty
    logWatering.mockImplementation(async (_farm: number, undo: boolean) => {
      water = undo ? thirsty : { ...thirsty, verdict: 'ok', deficit: 0, watered_today: true, since_watering: true }
      return { watered_on: undo ? null : '2026-08-03' }
    })
    show()
    await userEvent.click(await screen.findByRole('button', { name: t('waterLog') }))
    expect(logWatering).toHaveBeenLastCalledWith(7, false)
    expect(await screen.findByText(t('waterLogged'))).toBeInTheDocument()
    expect(screen.queryByText(t('weekUsed'))).not.toBeInTheDocument()   // 0 mm "this week" is not true
    await userEvent.click(screen.getByRole('button', { name: t('undoTap') }))
    expect(logWatering).toHaveBeenLastCalledWith(7, true)
    expect(await screen.findByRole('button', { name: t('waterLog') })).toBeInTheDocument()
  })

  it('is not asked of a rainfed field', async () => {
    water = { ...thirsty, verdict: 'dry', can_water: false }
    show()
    expect(await screen.findByText(t('wv_dry'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('waterLog') })).not.toBeInTheDocument()
  })
})
