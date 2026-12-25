// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { AlertView, FarmDevice, Home, TargetView, TrapReading } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import { isoDay } from '../../lib/dates'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Alerts from './Alerts'

// The trap count goes to the risk engine and, past the warning level, to an
// officer. An emptied box used to go as NaN.
const t = makeT('en')
const addTrap = vi.fn()
const addDevice = vi.fn()
const revokeDevice = vi.fn()
const addSensor = vi.fn()
const runRisk = vi.fn()
const traps = vi.fn()
const sensor = vi.fn()
let deviceRows: FarmDevice[] = []
let alertRows: Partial<AlertView>[] = []
let readOnly = false
let crop = 'rice'
const YSB = { id: 'rice_ysb', crop: 'rice', kind: 'pest', tier: 'diagnosable', name: 'Yellow stem borer', signature: '', trap_etl: 5, trap: { per: 'night', etl: 5, nights: 1 } } as TargetView
let pests: TargetView[] = [YSB]

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => ({ id: 1, role: 'farmer', name: 'Asha', email: null, is_demo: false, lang: 'en', profile: {} }),
      farms: async () => [{ id: 7, read_only: readOnly }],
      home: async () => ({ farm: { crop } }) as unknown as Home,
      alerts: async () => alertRows,
      notices: async () => ({ items: [], unread: 0 }),
      contact: async () => ({ email: null, email_pref: 'warnings', phones: 0, email_delivery: 'outbox' }),
      traps: () => traps(),
      sensor: () => sensor(),
      addSensor: (...a: unknown[]) => addSensor(...a),
      runRisk: (...a: unknown[]) => runRisk(...a),
      targets: async () => pests,
      addTrap: (...a: unknown[]) => addTrap(...a),
      devices: async () => deviceRows,
      addDevice: (...a: unknown[]) => addDevice(...a),
      revokeDevice: (...a: unknown[]) => revokeDevice(...a),
    },
  }
})

beforeEach(() => {
  clearCache()
  addTrap.mockReset()
  addDevice.mockReset()
  revokeDevice.mockReset()
  addSensor.mockReset().mockResolvedValue({ stored: 1 })
  runRisk.mockReset().mockResolvedValue({ issued: [] })
  traps.mockReset().mockResolvedValue([])
  sensor.mockReset().mockResolvedValue([])
  deviceRows = []
  alertRows = []
  readOnly = false
  crop = 'rice'
  pests = [YSB]
  localStorage.setItem('ar.farm', '7')
})

const screenUnderTest = (at = '/app/alerts') =>
  render(<MemoryRouter initialEntries={[at]}><AuthProvider><FarmerProvider><Alerts /></FarmerProvider></AuthProvider></MemoryRouter>)

describe('recording a trap count', () => {
  it('calls the threshold a warning level, and sends no count until both boxes hold whole numbers', async () => {
    addTrap.mockResolvedValue({ fired: [] })
    screenUnderTest()
    expect(await screen.findByRole('option', { name: /Yellow stem borer · warning at 5/ })).toBeInTheDocument()
    const record = screen.getByRole('button', { name: t('record') })
    await userEvent.type(screen.getByLabelText(t('mothsCaught')), '12')
    await userEvent.clear(screen.getByLabelText(t('trapCount')))
    expect(record).toBeDisabled()
    await userEvent.type(screen.getByLabelText(t('trapCount')), '2')
    await userEvent.click(record)
    expect(addTrap).toHaveBeenCalledWith(7, expect.objectContaining({ count: 12, traps: 2 }))
  })

  it('says how many more nights a catch at the level needs before it alerts', async () => {
    pests = [{ ...YSB, trap: { per: 'night', etl: 8, nights: 3 }, trap_etl: 8 }]
    addTrap.mockResolvedValue({ fired: [] })
    screenUnderTest()
    await screen.findByRole('option', { name: /3 nights in a row/ })
    await userEvent.type(screen.getByLabelText(t('mothsCaught')), '30')
    await userEvent.click(screen.getByRole('button', { name: t('record') }))
    expect(await screen.findByText(t('trapAboveOnce').replace('{n}', '3'))).toBeInTheDocument()
  })

  it('tells the farmer to walk the field when the first moths arrive', async () => {
    pests = [{ ...YSB, trap: { per: 'arrival', etl: null }, trap_etl: null }]
    addTrap.mockResolvedValue({ fired: [{ target: 'rice_ysb', trigger: 'trap', level: 'medium' }] })
    screenUnderTest()
    await screen.findByRole('option', { name: /first moths = alert/ })
    await userEvent.type(screen.getByLabelText(t('mothsCaught')), '1')
    await userEvent.click(screen.getByRole('button', { name: t('record') }))
    expect(await screen.findByText(t('trapArrived'))).toBeInTheDocument()
  })

  it('keeps the count in the box when it did not save', async () => {
    addTrap.mockRejectedValue(new ApiError(0, 'offline'))
    screenUnderTest()
    await screen.findByRole('option', { name: /Yellow stem borer/ })
    await userEvent.type(screen.getByLabelText(t('mothsCaught')), '4')
    await userEvent.click(screen.getByRole('button', { name: t('record') }))
    expect(await screen.findByRole('alert')).toHaveTextContent(t('notSaved'))
    expect(screen.getByLabelText(t('mothsCaught'))).toHaveValue(4)
  })

  it('opens at the traps from Home\'s trap tile', async () => {
    const seen: string[] = []
    const had = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = function (this: Element) { seen.push(this.id) }
    try {
      screenUnderTest('/app/alerts#traps')
      await waitFor(() => expect(seen).toContain('traps'))
    } finally {
      Element.prototype.scrollIntoView = had
    }
  })
})

const back = (n: number) => { const d = new Date(); d.setDate(d.getDate() - n); return isoDay(d) }
const reading = (over: Partial<TrapReading>): TrapReading => ({
  id: 1, device_id: null, target: 'rice_ysb', trap_type: 'pheromone', count: 6, traps: 1, nights: 1, recorded_on: back(0), per_trap_night: 6, ...over,
})
const chart = async (has: RegExp) => {
  await waitFor(() => expect(screen.getByRole('img', { name: new RegExp(t('trapLast7')) }).getAttribute('aria-label')).toMatch(has))
  return screen.getByRole('img', { name: new RegExp(t('trapLast7')) }).getAttribute('aria-label')!
}

// The chart has to agree with the warning, which pools and spreads the counts.
describe('the last seven nights in the traps', () => {
  it('pools two counts of one night over all their traps', async () => {
    traps.mockResolvedValue([reading({ count: 9, traps: 1 }), reading({ id: 2, count: 0, traps: 2, per_trap_night: 0 })])
    screenUnderTest()
    await screen.findByText(t('trapsShort'))
    expect(await chart(/: 3$/)).toBeTruthy()
  })

  it('shares a count over the nights it covers, and leaves out light traps and other pests', async () => {
    traps.mockResolvedValue([
      reading({ count: 12, nights: 3, per_trap_night: 4 }),
      reading({ id: 2, trap_type: 'light', count: 500 }),
      reading({ id: 3, target: 'rice_other', count: 70 }),
    ])
    screenUnderTest()
    await screen.findByText(t('trapsShort'))
    const said = await chart(/: 4/)
    expect(said.match(/: 4/g)).toHaveLength(3)
    expect(said).not.toMatch(/500|70/)
  })

  it('takes a device at its last word for a night it sent twice', async () => {
    traps.mockResolvedValue([
      reading({ id: 4, device_id: 5, count: 2, per_trap_night: 2 }),
      reading({ id: 5, device_id: 5, count: 12, per_trap_night: 12 }),
    ])
    screenUnderTest()
    await screen.findByText(t('trapsShort'))
    expect(await chart(/: 12$/)).toBeTruthy()
  })

  it('offers a retry, not an empty chart, when the counts could not be fetched', async () => {
    traps.mockRejectedValue(new ApiError(0, 'offline'))
    screenUnderTest()
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: new RegExp(t('trapLast7')) })).not.toBeInTheDocument()
    traps.mockResolvedValue([reading({})])
    await userEvent.click(screen.getByRole('button', { name: t('retry') }))
    await chart(/: 6$/)
  })
})

describe('writing down rain and a sensor by hand', () => {
  it('sends only what was filled in, for the day chosen on this phone\'s calendar', async () => {
    screenUnderTest()
    await userEvent.click(await screen.findByRole('button', { name: 'Yesterday' }))
    await userEvent.click(screen.getByRole('button', { name: '25' }))
    await userEvent.click(screen.getByRole('button', { name: t('saveReading') }))
    expect(await screen.findByText(t('readingSaved'))).toBeInTheDocument()
    expect(addSensor).toHaveBeenCalledWith(7, [{ on: back(1), rain_mm: 25 }])
    expect(runRisk).toHaveBeenCalledWith(7)
  })

  it('does not send a number the server would refuse', async () => {
    screenUnderTest()
    await userEvent.type(await screen.findByLabelText(t('sensorRh')), '140')
    await userEvent.click(screen.getByRole('button', { name: t('saveReading') }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText(t('sensorRh')))
    await userEvent.type(screen.getByLabelText(t('sensorTmin')), '35')
    await userEvent.type(screen.getByLabelText(t('sensorTmax')), '21')
    await userEvent.click(screen.getByRole('button', { name: t('saveReading') }))
    expect(addSensor).not.toHaveBeenCalled()
  })

  it('does not say a kept reading was lost when only the risk check failed', async () => {
    runRisk.mockRejectedValue(new ApiError(503, 'busy'))
    screenUnderTest()
    await userEvent.click(await screen.findByRole('button', { name: '10' }))
    await userEvent.click(screen.getByRole('button', { name: t('saveReading') }))
    expect(await screen.findByText(t('trapRecorded'))).toBeInTheDocument()
    expect(screen.queryByText(t('notSaved'))).not.toBeInTheDocument()
  })

  it('lists the week a sensor and the farmer gave, and skips days with nothing to show', async () => {
    sensor.mockResolvedValue([
      { on: back(0), rain_mm: 12, t_min: null, t_max: 33, rh_max: null },
      { on: back(1), rain_mm: null, t_min: null, t_max: null, rh_max: null },
    ])
    screenUnderTest()
    const list = (await screen.findByText(t('recentReadings'))).parentElement!
    expect(list.querySelectorAll('li')).toHaveLength(1)
    expect(list).toHaveTextContent('12 mm · 33°C')
  })

  it('still takes rain when the crop is not known', async () => {
    crop = ''
    screenUnderTest()
    expect(await screen.findByRole('button', { name: t('saveReading') })).toBeInTheDocument()
    expect(screen.queryByText(t('trapsShort'))).not.toBeInTheDocument()
  })
})

describe('the shared demo field', () => {
  it('offers no reading form and no device key', async () => {
    readOnly = true
    screenUnderTest()
    await screen.findByText(t('todayChecks'))
    await waitFor(() => expect(screen.queryByText(t('readingsTitle'))).not.toBeInTheDocument())
    expect(screen.queryByText(t('devicesTitle'))).not.toBeInTheDocument()
  })
})

describe('checks that are over', () => {
  it('names this week\'s answers, counts the earlier ones, and never lists one that expired', async () => {
    const row = (id: number, name: string, outcome: string, days: number) => ({ id, name, outcome, issued_on: back(days) })
    alertRows = [row(1, 'Blast', 'found', 2), row(2, 'Leaf folder', 'nothing_found', 30), row(3, 'Hispa', 'expired', 3)]
    screenUnderTest()
    expect(await screen.findByText('Blast')).toBeInTheDocument()
    expect(screen.getByText(t('answeredEarlier').replace('{n}', '1').replace('{f}', '0'))).toBeInTheDocument()
    expect(screen.queryByText('Hispa')).not.toBeInTheDocument()
    expect(screen.getByText(t('noChecks'))).toBeInTheDocument()
  })
})

// The device key is the one secret this app ever shows a farmer. It exists for
// exactly one render — the server keeps only its hash — so the screen has to
// put it in front of them once, say so, and never pretend it can be read back.
const device = (over: Partial<FarmDevice> = {}): FarmDevice => ({
  id: 1, farm_id: 7, label: 'Canopy probe', kind: 'sensor', token_prefix: 'ark_abc1234',
  created_at: null, last_seen_at: null, quiet: true, readings: 0, revoked: false, may_stop: true, ...over,
})

describe('the devices posting to a field', () => {
  it('shows a new key once, and says that it is shown once', async () => {
    addDevice.mockResolvedValue(device({ token: 'ark_secret-key-value' }))
    screenUnderTest()
    await userEvent.click(await screen.findByRole('button', { name: /add a device|उपकरण/i }))
    await userEvent.type(screen.getByPlaceholderText(/pheromone trap, north corner/i), 'Canopy probe')
    deviceRows = [device()]
    await userEvent.click(screen.getByRole('button', { name: /add a device|उपकरण जोड/i }))

    expect(await screen.findByText('ark_secret-key-value')).toBeInTheDocument()
    expect(screen.getByText(/shown once/i)).toBeInTheDocument()
    expect(addDevice).toHaveBeenCalledWith(7, 'Canopy probe', 'sensor')
  })

  it('marks a device that has never posted as quiet, not as working', async () => {
    deviceRows = [device()]
    screenUnderTest()
    expect(await screen.findByText(/nothing yet/i)).toBeInTheDocument()
  })

  it('says in words that a device which used to send has stopped', async () => {
    deviceRows = [device({ last_seen_at: '2026-07-14T06:00:00', readings: 12, quiet: true })]
    screenUnderTest()
    expect(await screen.findByText(/no longer sending\. check the battery/i)).toBeInTheDocument()
    expect(screen.getByText(/12 readings/i)).toBeInTheDocument()
  })

  it('says nothing about batteries for a device that is sending, or was stopped on purpose', async () => {
    deviceRows = [
      device({ last_seen_at: '2026-07-14T06:00:00', readings: 12, quiet: false }),
      device({ id: 2, label: 'Old trap', last_seen_at: '2026-06-01T06:00:00', readings: 3, quiet: true, revoked: true }),
    ]
    screenUnderTest()
    await screen.findByText('Old trap')
    expect(screen.queryByText(/check the battery/i)).not.toBeInTheDocument()
  })

  it('says which officer hung a device the farmer did not add', async () => {
    deviceRows = [
      device({ added_by: 'Dr. Kale', by_officer: true }),
      device({ id: 2, label: 'My trap', added_by: 'Asha', by_officer: false, yours: true }),
    ]
    screenUnderTest()
    expect(await screen.findByText('Added by Dr. Kale')).toBeInTheDocument()
    expect(screen.queryByText(/added by asha/i)).not.toBeInTheDocument()
  })

  it('offers no way to stop a device that is already stopped', async () => {
    deviceRows = [device({ revoked: true })]
    screenUnderTest()
    await screen.findByText('Canopy probe')
    expect(screen.queryByRole('button', { name: /stop this device/i })).not.toBeInTheDocument()
  })

  it('revokes a live device through the field it belongs to', async () => {
    deviceRows = [device({ last_seen_at: '2026-07-14T06:00:00', readings: 12 })]
    revokeDevice.mockResolvedValue(device({ revoked: true }))
    screenUnderTest()
    await userEvent.click(await screen.findByRole('button', { name: /stop this device/i }))
    expect(revokeDevice).toHaveBeenCalledWith(7, 1)
  })

  it('says so when a device could not be stopped', async () => {
    deviceRows = [device({ last_seen_at: '2026-07-14T06:00:00', readings: 12, quiet: false })]
    revokeDevice.mockRejectedValue(new Error('offline'))
    screenUnderTest()
    await userEvent.click(await screen.findByRole('button', { name: /stop this device/i }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('does not claim the key was copied when the phone refused to copy it', async () => {
    addDevice.mockResolvedValue(device({ token: 'ark_secret-key-value' }))
    const user = userEvent.setup()
    screenUnderTest()
    await user.click(await screen.findByRole('button', { name: /add a device/i }))
    await user.type(screen.getByPlaceholderText(/pheromone trap, north corner/i), 'Probe')
    await user.click(screen.getByRole('button', { name: /add a device/i }))
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
    await user.click(await screen.findByRole('button', { name: /copy the key/i }))
    expect(write).toHaveBeenCalled()
    expect(screen.queryByText(/^copied$/i)).not.toBeInTheDocument()
  })
})
