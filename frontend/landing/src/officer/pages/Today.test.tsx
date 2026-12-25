// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { clearCache } from '../../lib/hooks'
import MapPage from './MapPage'
import Today from './Today'

const who = { supervisor: true, demo: false }
vi.mock('../../auth/AuthContext', () => ({
  useAuth: () => ({ me: { id: 1, name: 'Dr. Kale', is_demo: who.demo, profile: { supervisor: who.supervisor } } }),
}))
vi.mock('../HotspotMap', () => ({ default: () => <div>the map</div>, STATUS_COLOR: {} }))

const route = vi.fn()
const hotspots = vi.fn()
const work = {
  sla_hours: 24, overdue_count: 1, overdue_snoozed: 0, open_count: 3, unrouted: [5, 6], pending_officers: 0,
  unnamed_problems: 0, overdue_cases: [{ id: 9, district: 'Bhandara', hours: 30.2 }],
  building: [{ target: 'rice_blast', name: 'Rice blast', crop: 'rice', farms: 4 }],
}
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  const never = () => new Promise(() => undefined)
  return {
    ...real,
    api: {
      ...real.api, worklist: async () => work, summary: never, trends: never, followupOutcomes: never, smsRecent: never,
      routeCases: async () => route(),
      hotspots: (q: unknown) => { hotspots(q); return never() },
      targets: async () => [{ id: 'maize_fall_armyworm', name: 'Fall armyworm' }],
    },
  }
})

beforeEach(() => {
  clearCache()
  route.mockReset().mockResolvedValue({ assigned: 2 })
  hotspots.mockReset()
  Object.assign(who, { supervisor: true, demo: false })
})

describe('an officer opening the day', () => {
  const open = async () => {
    render(<MemoryRouter><Today /></MemoryRouter>)
    await screen.findByText('Rice blast')
  }
  const routeThem = () => screen.queryByRole('button', { name: /route them/i })

  it('sees what is late, with the way to it', async () => {
    await open()
    const hrefs = screen.getAllByRole('link').map((a) => a.getAttribute('href'))
    expect(hrefs).toContain('/officer/queue?overdue=1')
    expect(hrefs).toContain('/officer/advisories?target=rice_blast&crop=rice')
  })

  it('routes the backlog as a supervisor', async () => {
    await open()
    await userEvent.click(routeThem()!)
    expect(route).toHaveBeenCalledTimes(1)
  })

  it('offers that to no other officer, and not to the shared demo one', async () => {
    who.supervisor = false
    await open()
    expect(routeThem()).toBeNull()
  })

  it('offers it to no demo officer, whatever their rank', async () => {
    who.demo = true
    await open()
    expect(routeThem()).toBeNull()
  })
})

describe('the map', () => {
  it('asks for one problem of one crop over one period, and drops the problem with the crop', async () => {
    render(<MemoryRouter initialEntries={['/officer/map?crop=maize&target=maize_fall_armyworm&days=14']}><MapPage /></MemoryRouter>)
    expect(hotspots).toHaveBeenLastCalledWith(expect.objectContaining({ days: 14, crop: 'maize', target: 'maize_fall_armyworm' }))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /crop/i }), 'rice')
    expect(hotspots).toHaveBeenLastCalledWith(expect.objectContaining({ days: 14, crop: 'rice', target: '' }))
  })

  it('reads a period it does not offer as its usual one', () => {
    render(<MemoryRouter initialEntries={['/officer/map?days=9999']}><MapPage /></MemoryRouter>)
    expect(hotspots).toHaveBeenLastCalledWith(expect.objectContaining({ days: 45 }))
  })
})
