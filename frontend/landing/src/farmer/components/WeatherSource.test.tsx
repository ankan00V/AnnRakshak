// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Farm, WeatherView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider, useFarmer } from '../FarmerContext'
import { sourceParts } from '../weatherSource'
import { WeatherAge } from './WeatherSource'

// A three-day-old copy of the forecast, served after an outage, used to read
// "Updated 14:05" — this afternoon, to anybody looking — and the weather
// screen never said where any of its numbers came from.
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

function Sources({ v }: { v: WeatherView }) {
  const { t } = useFarmer()
  return <p>{sourceParts(v, t).join(' · ')}</p>
}

function inApp(node: React.ReactNode) {
  localStorage.setItem('ar.farm', '7')
  return render(<MemoryRouter><FarmerProvider>{node}</FarmerProvider></MemoryRouter>)
}

beforeEach(() => clearCache())

describe('how old the weather is, and where it came from', () => {
  it('shows the fetch time for a fresh copy', () => {
    inApp(<WeatherAge v={view({})} />)
    expect(screen.getByText('Updated 14:05')).toBeInTheDocument()
  })

  it('says how old an outdated copy is instead of a bare time', () => {
    inApp(<WeatherAge v={view({ outdated: true, age_minutes: 3 * 1440 })} />)
    expect(screen.getByRole('status')).toHaveTextContent('Saved 3 days ago — not live')
    expect(screen.queryByText(/Updated/)).not.toBeInTheDocument()
  })

  it('names the forecast, a measured "now" and ISRO rain', () => {
    inApp(<Sources v={view({ source: { forecast: 'Open-Meteo', current: 'OpenWeather (observed)', soil: null, et0: '', rain: 'ISRO INSAT-3DS (MOSDAC)' } })} />)
    expect(screen.getByText('Open-Meteo · now measured at Nagpur · ISRO satellite rain')).toBeInTheDocument()
  })

  it('calls a modelled "now" modelled, and an outdated copy has no "now" to name', () => {
    inApp(<Sources v={view({ source: { forecast: 'Open-Meteo', current: 'Open-Meteo (modelled)', soil: null, et0: '' } })} />)
    expect(screen.getByText('Open-Meteo · modelled, not measured')).toBeInTheDocument()
  })

  it('names no "now" for an outdated copy', () => {
    inApp(<Sources v={view({ outdated: true })} />)
    expect(screen.getByText('Open-Meteo')).toBeInTheDocument()
  })
})
