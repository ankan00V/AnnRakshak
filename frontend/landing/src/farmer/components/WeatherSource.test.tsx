// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Farm, WeatherView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import { WeatherAge } from './WeatherSource'

// A three-day-old copy of the forecast, served after an outage, used to read
// "Updated 14:05" — this afternoon, to anybody looking.
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, farms: async () => [{ id: 7, read_only: false }] as Farm[] } }
})

function view(over: Partial<WeatherView>): WeatherView {
  return {
    fetched_at: '2026-12-14T14:05', stale: false, age_minutes: 10, outdated: false,
    source: { forecast: 'Open-Meteo', current: 'OpenWeather (observed)', soil: null, et0: 'FAO-56' },
    current: { station: 'Nagpur' },
    ...over,
  } as WeatherView
}

function inApp(node: React.ReactNode) {
  localStorage.setItem('ar.farm', '7')
  return render(<MemoryRouter><FarmerProvider>{node}</FarmerProvider></MemoryRouter>)
}

beforeEach(() => clearCache())

describe('how old the weather is', () => {
  it('says nothing over a fresh copy: no time and no name of a service', () => {
    const { container } = inApp(<WeatherAge v={view({})} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('says how old an outdated copy is instead of a bare time', () => {
    inApp(<WeatherAge v={view({ outdated: true, age_minutes: 3 * 1440 })} />)
    expect(screen.getByRole('status')).toHaveTextContent('Saved 3 days ago — not live')
  })
})
