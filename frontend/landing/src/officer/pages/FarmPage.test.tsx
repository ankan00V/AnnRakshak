// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { FarmDevice, FarmDossier } from '../../api/types'
import { outcomeWord } from '../../expert/ExpertConsole'
import { makeT } from '../../lib/i18n'
import FarmPage from './FarmPage'

const t = makeT('en')

// A key to a trap writes into the farmer's field, so the page offers one only
// to the officer whose work this field is, and stops only what is theirs.

let mayAdd = true
let devices: FarmDevice[] = []
let alerts: Partial<FarmDossier['alerts'][number]>[] = []
let profile: { supervisor: boolean; districts: string[] }

vi.mock('../../auth/AuthContext', () => ({ useAuth: () => ({ me: { id: 1, name: 'Dr. Kale', profile } }) }))
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farmDossier: async () => ({
        farm: { id: 7, farmer_name: 'Sunita', crop_name: 'Rice', district: 'Bhandara', stage_name: 'Tillering',
          das: 40, area_acres: 2, phone: null, phone_held: 'take_case' },
        may_add_device: mayAdd, open_problems: 0, problems: [], cases: [], alerts, inspection_rate: null,
        found_rate: null, confirmations: [],
      }) as unknown as FarmDossier,
      devices: async () => devices,
    },
  }
})

const device = (over: Partial<FarmDevice>): FarmDevice => ({
  id: 1, farm_id: 7, label: 'Trap', kind: 'trap', token_prefix: 'ark_abc1234', created_at: null,
  last_seen_at: null, quiet: true, readings: 0, revoked: false, may_stop: false, ...over,
})

const show = () => render(
  <MemoryRouter initialEntries={['/officer/farm/7']}>
    <Routes><Route path="/officer/farm/:id" element={<FarmPage />} /></Routes>
  </MemoryRouter>,
)

beforeEach(() => {
  mayAdd = true
  devices = []
  alerts = []
  profile = { supervisor: false, districts: ['Bhandara'] }
})

describe('a warning nobody answered', () => {
  const alert = (outcome: string | null) => ({ id: 3, name: 'Blast', trigger: 'weather', level: 'high',
    issued_on: '2026-12-20', outcome }) as Partial<FarmDossier['alerts'][number]>

  it('says it closed with no answer, and can still be answered when the farmer rings', async () => {
    alerts = [alert('expired')]
    show()
    expect(await screen.findByText('closed, no answer')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('offFoundIt') })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('offNothing') })).toBeInTheDocument()
  })

  it('is finished with once somebody has looked', async () => {
    alerts = [alert('nothing_found')]
    show()
    expect(await screen.findByText(t('offOutcome_nothing_found'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('offFoundIt') })).not.toBeInTheDocument()
  })

  it('has a word for every answer the server keeps', () => {
    for (const o of ['open', 'snoozed', 'found', 'nothing_found', 'withdrawn', 'expired']) {
      expect(outcomeWord(o, t), o).not.toMatch(/offOutcome_/)
    }
  })
})

describe('an officer and the devices in a field', () => {
  it('offers no form, and no farmer\'s number, on a field that is not theirs to work', async () => {
    mayAdd = false
    show()
    expect(await screen.findByText(/devices here are added by the farmer/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /add a device/i })).not.toBeInTheDocument()
    expect(screen.getByText(/take this case to see the farmer's number/i)).toBeInTheDocument()
  })

  it('says a key ends with the case, except to the supervisor of the district', async () => {
    show()
    expect(await screen.findByText(/your key stops when the case is closed/i)).toBeInTheDocument()
  })

  it('does not say so to the supervisor who answers for the district', async () => {
    profile = { supervisor: true, districts: ['Bhandara'] }
    show()
    expect(await screen.findByRole('button', { name: /add a device/i })).toBeInTheDocument()
    expect(screen.queryByText(/your key stops/i)).not.toBeInTheDocument()
  })

  it('stops the officer\'s own device and leaves the farmer\'s alone', async () => {
    devices = [device({ label: 'Farmer trap', added_by: 'Sunita' }),
      device({ id: 2, label: 'My probe', added_by: 'Dr. Kale', yours: true, may_stop: true })]
    show()
    expect(await screen.findByText(/added by sunita/i)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /stop this device/i })).toHaveLength(1)
  })
})
