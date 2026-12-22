import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { AlertView, Farm, FarmDevice, Home } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import Alerts from './Alerts'

// The device key is the one secret this app ever shows a farmer. It exists for
// exactly one render — the server keeps only its hash — so the screen has to
// put it in front of them once, say so, and never pretend it can be read back.

const addDevice = vi.fn()
const revokeDevice = vi.fn()
let deviceRows: FarmDevice[] = []

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [{ id: 7, read_only: false, crop: 'rice' }] as unknown as Farm[],
      home: async () => ({ farm: { crop: 'rice' }, problems: [] }) as unknown as Home,
      alerts: async () => [] as AlertView[],
      targets: async () => [],
      traps: async () => [],
      notices: async () => [],
      notifyPrefs: async () => ({ email: null, email_pref: 'off', sms: null, sms_pref: 'off' }),
      devices: async () => deviceRows,
      addDevice: (...a: unknown[]) => addDevice(...a),
      revokeDevice: (...a: unknown[]) => revokeDevice(...a),
    },
  }
})

function screenUnderTest() {
  localStorage.setItem('ar.farm', '7')
  return render(
    <MemoryRouter>
      <FarmerProvider><Alerts /></FarmerProvider>
    </MemoryRouter>,
  )
}

const device = (over: Partial<FarmDevice> = {}): FarmDevice => ({
  id: 1, farm_id: 7, label: 'Canopy probe', kind: 'sensor', token_prefix: 'ark_abc1234',
  created_at: null, last_seen_at: null, quiet: true, readings: 0, revoked: false, ...over,
})

beforeEach(() => {
  addDevice.mockReset()
  revokeDevice.mockReset()
  deviceRows = []
  clearCache()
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
