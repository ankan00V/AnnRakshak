// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { OtpSent } from '../api/types'
import { FarmerProvider } from '../farmer/FarmerContext'
import { clearCache } from '../lib/hooks'
import { makeT } from '../lib/i18n'
import { AuthProvider } from './AuthContext'
import Login from './Login'

// A Cloudflare token is good for one request. "Resend" on a code that never
// came used to carry the token the first request had spent, and with real
// keys the farmer was told they were not a person.
const t = makeT('en')
const requestOtp = vi.fn()
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: () => Promise.reject(new real.ApiError(401, 'Please sign in.')),
      authOptions: async () => ({
        districts: [], crops: [], languages: [], irrigation: [], designations: [], departments: [],
        qualifications: [], specialities: [], demo_login: false, turnstile_sitekey: 'site-key',
        otp: { digits: 6, minutes: 5, channel: 'email', sms: false },
      }),
      requestOtp: (b: unknown) => requestOtp(b),
    },
  }
})

let solved: (token: string) => void = () => undefined
const reset = vi.fn()

beforeEach(() => {
  clearCache()
  requestOtp.mockReset()
  reset.mockReset()
  window.turnstile = {
    render: (_el: HTMLElement, opts: Record<string, unknown>) => {
      solved = opts.callback as (token: string) => void
      return 'widget-1'
    },
    remove: () => undefined,
    reset: (id?: string) => reset(id),
  }
})
afterEach(() => { delete window.turnstile })

describe('the person check on sign-in', () => {
  it('sends each code request with a token of its own, and waits for one', async () => {
    requestOtp.mockResolvedValue({ challenge_id: 'c1', channel: 'email', sent_to: 'r••@example.in',
      expires_in: 300, resend_in: 0, digits: 6 } as unknown as OtpSent)
    render(<MemoryRouter><AuthProvider><FarmerProvider><Login /></FarmerProvider></AuthProvider></MemoryRouter>)
    await userEvent.type(await screen.findByLabelText(t('authIdentifier')), '9876543210')
    await userEvent.click(screen.getByRole('button', { name: t('authNext') }))

    const send = await screen.findByRole('button', { name: t('authSendCode') })
    await waitFor(() => expect(send).toBeDisabled())          // the box has not been passed yet
    act(() => solved('token-1'))
    await waitFor(() => expect(send).toBeEnabled())
    await userEvent.click(send)
    await waitFor(() => expect(requestOtp).toHaveBeenCalledOnce())
    expect(requestOtp.mock.calls[0][0]).toMatchObject({ turnstile_token: 'token-1' })
    expect(reset).toHaveBeenCalledWith('widget-1')            // asked for the next one at once

    const resend = await screen.findByRole('button', { name: t('authResend') })
    expect(resend).toBeDisabled()                             // not with the spent token
    act(() => solved('token-2'))
    await waitFor(() => expect(resend).toBeEnabled())
    await userEvent.click(resend)
    await waitFor(() => expect(requestOtp).toHaveBeenCalledTimes(2))
    expect(requestOtp.mock.calls[1][0]).toMatchObject({ turnstile_token: 'token-2' })
  })
})
