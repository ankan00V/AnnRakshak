// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { Farm, Home as HomeData, ProblemView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Home from './Home'

// Home's field badge is the largest claim the app makes, and the weather panel
// is the first thing a farmer checks before spraying. Neither may say more
// than the app knows.
const t = makeT('en')
const home = vi.fn()
const weather = vi.fn()
const farms = vi.fn()

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      home: (...a: unknown[]) => home(...a),
      weather: (...a: unknown[]) => weather(...a),
      crops: async () => [],
      farms: (...a: unknown[]) => farms(...a),
    },
  }
})

const farm = {
  id: 7, farmer_name: 'Asha', crop: 'rice', crop_name: 'Rice', photo_diagnosis: true, variety: null,
  district: 'Bhandara', village: 'Lakhni', lat: 21.1, lon: 79.6, location_source: 'gps', area_acres: 2,
  sowing_date: '2026-10-01', date_basis: 'sown', stage: 'tillering', stage_name: 'Tillering', das: 80,
  lang: 'en', is_demo: false, status: 'growing',
} as Farm

const blast = {
  id: 3, farm_id: 7, status: 'open', severity: 'medium', opened_at: new Date().toISOString().slice(0, 19),
  target: 'rice_blast', name: 'Rice blast', image_url: null, gate_outcome: 'advise', gate_reason: 'OK',
  confidence: 0.9, is_stub: false, advisory_source: 'model', advisory: null, case: null, expert: null, followup: null,
} as ProblemView

const data = (problems: ProblemView[]): HomeData => ({
  farm, weather: { source: 'test', days: [] }, rain_context: null, alerts: [], problems, followups_due: [],
  model: { is_stub: false, model_version: 'test' },
})

function open() {
  localStorage.setItem('ar.farm', '7')
  return render(<MemoryRouter><FarmerProvider><Home /></FarmerProvider></MemoryRouter>)
}

beforeEach(() => {
  clearCache()
  home.mockReset()
  weather.mockReset()
  farms.mockReset()
  farms.mockResolvedValue([])
})

describe('Home', () => {
  it('says under treatment, not healthy, the day after a disease was advised', async () => {
    home.mockResolvedValue(data([blast]))
    weather.mockRejectedValue(new ApiError(503, 'weather unavailable'))
    open()
    expect(await screen.findByText(t('statusTreating'))).toBeInTheDocument()
    expect(screen.queryByText(t('statusHealthy'))).not.toBeInTheDocument()
  })

  it('says the weather could not be fetched rather than leaving the panel out', async () => {
    home.mockResolvedValue(data([]))
    weather.mockRejectedValue(new ApiError(0, 'offline'))
    open()
    expect((await screen.findAllByText(t('weatherUnavailable'))).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: t('retry') }).length).toBeGreaterThan(0)
    expect(screen.getByText(t('statusQuiet'))).toBeInTheDocument()
  })

  it('shows every question due, two first and the rest in place, not just two', async () => {
    const due = [1, 2, 3].map((id) => ({ id, problem_id: id, due_on: '2026-12-20', name: `Problem ${id}` }))
    home.mockResolvedValue({ ...data([]), followups_due: due })
    weather.mockRejectedValue(new ApiError(0, 'offline'))
    open()
    expect(await screen.findByText('Problem 2')).toBeInTheDocument()
    expect(screen.queryByText('Problem 3')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: t('moreFollowups').replace('{n}', '1') }))
    expect(screen.getByText('Problem 3')).toBeInTheDocument()
  })

  it('says "switch field" in words when the farmer has more than one', async () => {
    home.mockResolvedValue(data([]))
    weather.mockRejectedValue(new ApiError(0, 'offline'))
    farms.mockResolvedValue([farm, { ...farm, id: 8 }])
    open()
    expect(await screen.findByText(t('switchFarm'))).toBeInTheDocument()
  })
})
