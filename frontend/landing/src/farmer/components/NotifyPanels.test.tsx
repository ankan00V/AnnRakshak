import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Me } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import { NotifySettings } from './NotifyPanels'

// A field's email went wherever the box said: the one address in the app that
// nobody had to prove. Now the field's mail goes to the account's proved
// address, and a farmer without one proves one right here.
const t = makeT('en')
let me: Me
const saveContact = vi.fn()

vi.mock('../../lib/push', () => ({
  pushState: async () => 'unsupported',
  enablePush: async () => 'on',
  disablePush: async () => 'off',
}))

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => me,
      farms: async () => [{ id: 7, read_only: false }],
      contact: async () => ({ email: null, email_pref: 'warnings', account_email: me.email, phones: 0,
                              email_delivery: 'outbox' }),
      saveContact: (...a: unknown[]) => saveContact(...a),
    },
  }
})

const farmer = (over: Partial<Me>): Me => ({
  id: 1, role: 'farmer', name: 'Asha Patil', phone: null, pending_phone: '+919876543210', email: null,
  lang: 'en', is_demo: false, email_pref: 'warnings', pending_email: null, sms_pref: 'warnings',
  sms_available: false, created_at: null, profile: { district: 'Bhandara', village: 'Lakhni' }, ...over,
}) as Me

function open() {
  localStorage.setItem('ar.farm', '7')
  return render(
    <MemoryRouter>
      <AuthProvider><FarmerProvider><NotifySettings /></FarmerProvider></AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  saveContact.mockReset()
  clearCache()
  localStorage.clear()
})

describe('where a field\'s email goes', () => {
  it('goes to the address the account proved, with no box to type another', async () => {
    me = farmer({ email: 'asha@example.com' })
    saveContact.mockResolvedValue({ email: 'asha@example.com', email_pref: 'all', account_email: 'asha@example.com',
                                    phones: 0, email_delivery: 'outbox' })
    open()
    expect(await screen.findByText('asha@example.com')).toBeInTheDocument()
    expect(screen.queryByPlaceholderText(t('emailPlaceholder'))).not.toBeInTheDocument()
    await userEvent.click(screen.getByLabelText(t('emailPref_all')))
    await userEvent.click(screen.getByRole('button', { name: t('saveBtn') }))
    expect(saveContact).toHaveBeenCalledWith(7, 'asha@example.com', 'all')
  })

  it('asks a farmer with no proved address to prove one first', async () => {
    me = farmer({ email: null })
    open()
    expect(await screen.findByText(t('emailAddTitle'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('emailSendCode') })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('saveBtn') })).not.toBeInTheDocument()
  })
})
