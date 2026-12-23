import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { FarmDevice, Home } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Alerts from './Alerts'

// The trap count goes to the risk engine and, past the warning level, to an
// officer. An emptied box used to go as NaN.
const t = makeT('en')
const addTrap = vi.fn()
const addDevice = vi.fn()
const revokeDevice = vi.fn()
let deviceRows: FarmDevice[] = []

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => ({ id: 1, role: 'farmer', name: 'Asha', email: null, is_demo: false, lang: 'en', profile: {} }),
      farms: async () => [{ id: 7, read_only: false }],
      home: async () => ({ farm: { crop: 'rice' } }) as unknown as Home,
      alerts: async () => [],
      notices: async () => ({ items: [], unread: 0 }),
      contact: async () => ({ email: null, email_pref: 'warnings', phones: 0, email_delivery: 'outbox' }),
      traps: async () => [],
      targets: async () => [{ id: 'rice_ysb', crop: 'rice', kind: 'pest', tier: 'diagnosable', name: 'Yellow stem borer', signature: '', trap_etl: 5, trap: { per: 'night', etl: 5, nights: 1 } }],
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
  deviceRows = []
  localStorage.setItem('ar.farm', '7')
})

const screenUnderTest = () =>
  render(<MemoryRouter><AuthProvider><FarmerProvider><Alerts /></FarmerProvider></AuthProvider></MemoryRouter>)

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
