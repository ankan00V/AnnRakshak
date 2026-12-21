import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Home } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Alerts from './Alerts'

// The trap count goes to the risk engine and, past the warning level, to an
// officer. An emptied box used to go as NaN.
const t = makeT('en')
const addTrap = vi.fn()

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [{ id: 7, read_only: false }],
      home: async () => ({ farm: { crop: 'rice' } }) as unknown as Home,
      alerts: async () => [],
      notices: async () => ({ items: [], unread: 0 }),
      contact: async () => ({ email: null, email_pref: 'warnings', phones: 0, email_delivery: 'outbox' }),
      traps: async () => [],
      targets: async () => [{ id: 'rice_ysb', crop: 'rice', kind: 'pest', tier: 'diagnosable', name: 'Yellow stem borer', signature: '', trap_etl: 5 }],
      addTrap: (...a: unknown[]) => addTrap(...a),
    },
  }
})

beforeEach(() => {
  clearCache()
  addTrap.mockReset()
  localStorage.setItem('ar.farm', '7')
})

describe('recording a trap count', () => {
  it('calls the threshold a warning level, and sends no count until both boxes hold whole numbers', async () => {
    addTrap.mockResolvedValue({ fired: [] })
    render(<MemoryRouter><FarmerProvider><Alerts /></FarmerProvider></MemoryRouter>)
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
