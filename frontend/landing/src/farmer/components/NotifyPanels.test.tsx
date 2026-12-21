import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import { NoticeInbox, NotifySettings } from './NotifyPanels'

// A failed request is never "nothing here", and never green. Out of signal at
// the field edge, "no warnings" is reassurance the app has no grounds for.
const t = makeT('en')
const notices = vi.fn()
const contact = vi.fn()
const emailTest = vi.fn()

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [],
      notices: (...a: unknown[]) => notices(...a),
      markRead: async () => ({}),
      contact: (...a: unknown[]) => contact(...a),
      emailTest: (...a: unknown[]) => emailTest(...a),
    },
  }
})

function open(ui: React.ReactNode) {
  localStorage.setItem('ar.farm', '7')
  return render(<MemoryRouter><FarmerProvider>{ui}</FarmerProvider></MemoryRouter>)
}

beforeEach(() => {
  clearCache()
  notices.mockReset()
  contact.mockReset()
  emailTest.mockReset()
})

describe('the warnings inbox and its settings when a request fails', () => {
  it('says the inbox could not be fetched, not that there are no warnings', async () => {
    notices.mockRejectedValue(new ApiError(0, 'offline'))
    open(<NoticeInbox />)
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.queryByText(t('noNotices'))).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('retry') })).toBeInTheDocument()
  })

  it('says an email that did not go in ember, in the farmer\'s words, without the mail server\'s', async () => {
    contact.mockResolvedValue({ email: 'asha@example.com', email_pref: 'warnings', phones: 0, email_delivery: 'live' })
    emailTest.mockRejectedValue(new ApiError(502, 'email not sent', undefined, 'email_not_sent'))
    open(<NotifySettings />)
    await userEvent.click(await screen.findByRole('button', { name: t('emailTestBtn') }))
    const said = await screen.findByRole('alert')
    expect(said).toHaveTextContent(t('errEmailNotSent'))
    expect(said.className).toMatch(/text-ember/)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('does not offer a blank email form when the saved address could not be fetched', async () => {
    contact.mockRejectedValue(new ApiError(0, 'offline'))
    open(<NotifySettings />)
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('saveBtn') })).not.toBeInTheDocument()
  })
})
