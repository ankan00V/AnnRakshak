// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../api/client'
import type { Me, Role } from '../api/types'
import { FarmerProvider } from '../farmer/FarmerContext'
import { clearCache } from '../lib/hooks'
import { makeT } from '../lib/i18n'
import { AuthProvider, useAuth } from './AuthContext'
import Login from './Login'
import SignupExpert from './SignupExpert'
import { noteTrusted } from './trusted'

// One-tap sign-in on a browser its owner chose to trust. For a farmer the
// choice comes first: nothing about their browser is read or sent until they
// press the button or tick the box.
const t = makeT('en')
const calls = {
  deviceId: vi.fn(), check: vi.fn(), tapIn: vi.fn(), trust: vi.fn(), otp: vi.fn(), login: vi.fn(), signup: vi.fn(),
}
vi.mock('./device', () => ({ deviceId: () => calls.deviceId() }))
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: () => Promise.reject(new real.ApiError(401, 'Please sign in.')),
      authOptions: async () => ({
        districts: [], languages: [], irrigation: [], demo_login: false, turnstile_sitekey: null,
        salutations: [{ id: 'dr', name: 'Dr.' }],
        designations: [{ id: 'kvk_scientist', name: 'KVK scientist' }],
        departments: [{ id: 'state_agri', name: 'State agriculture department' }],
        qualifications: [{ id: 'msc_agri', name: 'M.Sc. (Agri)', group: 'Postgraduate' },
                         { id: 'other', name: 'Other', group: null }],
        specialities: [{ id: 'entomology', name: 'Entomology' }, { id: 'other', name: 'Other' }],
        crops: [{ id: 'rice', name: 'Rice' }],
        otp: { digits: 6, minutes: 5, channel: 'email', sms: false },
      }),
      places: async () => ({ states: [{ name: 'Maharashtra', districts: [{ name: 'Nagpur' }, { name: 'Bhandara' }] }] }),
      checkIdentifiers: async () => ({ free: true, field: null, message: null }),
      requestOtp: (b: unknown) => calls.otp(b),
      login: (...a: unknown[]) => calls.login(...a),
      deviceCheck: (...a: unknown[]) => calls.check(...a),
      deviceLogin: (...a: unknown[]) => calls.tapIn(...a),
      deviceTrust: (...a: unknown[]) => calls.trust(...a),
      signupExpert: (b: unknown) => calls.signup(b),
    },
  }
})

const person = (role: Role): Me => ({
  id: 1, role, name: role === 'farmer' ? 'Sunita Bhoyar' : 'S. Kale', phone: '+919876543210',
  email: 'a@example.in', lang: 'en', is_demo: false, farm_ids: [7], profile: null,
} as unknown as Me)

function Who() {
  return <p data-testid="who">{useAuth().me?.name ?? 'nobody'}</p>
}
function open(role: Role, screenEl = <Login />) {
  return render(
    <MemoryRouter initialEntries={[`/login?role=${role}`]}>
      <AuthProvider><FarmerProvider><Who />{screenEl}</FarmerProvider></AuthProvider>
    </MemoryRouter>)
}
const oneTap = () => screen.findByRole('button', { name: new RegExp(t('authDeviceSignIn')) })
const trustBox = () => screen.findByRole('checkbox', { name: new RegExp(t('authTrustDevice')) })

async function withCode() {
  await userEvent.type(await screen.findByLabelText(t('authIdentifier')), '9876543210')
  await userEvent.click(screen.getByRole('button', { name: t('authNext') }))
}
async function enterCode(send: string) {
  await userEvent.click(await screen.findByRole('button', { name: send }))
  await userEvent.type(await screen.findByLabelText(t('authEnterCode')), '123456')
}

beforeEach(() => {
  clearCache()
  localStorage.clear()
  Object.values(calls).forEach((f) => f.mockReset())
  calls.deviceId.mockResolvedValue('browser-1')
  calls.otp.mockResolvedValue({ challenge_id: 'c1', channel: 'email', sent_to: 'a••@example.in',
    expires_in: 300, resend_in: 0, digits: 6 })
  calls.trust.mockResolvedValue({ trusted: true, days: 30 })
})

describe("a farmer's browser", () => {
  it('is not read or sent by an ordinary sign-in with a code', async () => {
    calls.login.mockResolvedValue(person('farmer'))
    open('farmer')
    await withCode()
    await enterCode(t('authSendCode'))
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('Sunita Bhoyar'))
    expect(calls.deviceId).not.toHaveBeenCalled()
    expect(calls.check).not.toHaveBeenCalled()
    expect(calls.trust).not.toHaveBeenCalled()
    expect(calls.otp.mock.calls[0][0].device).toBeUndefined()
    expect(calls.login.mock.calls[0][4]).toBeUndefined()
  })

  it('signs them in with one tap once trusted', async () => {
    calls.check.mockResolvedValue({ available: true, who: '+91 ••••••3210' })
    calls.tapIn.mockResolvedValue(person('farmer'))
    open('farmer')
    await userEvent.click(await oneTap())
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('Sunita Bhoyar'))
    expect(calls.check).toHaveBeenCalledWith('browser-1', 'farmer')
    expect(calls.tapIn).toHaveBeenCalledWith('browser-1', 'en', 'farmer')
  })

  it('says whose account it opens as the page opens, once they have trusted it', async () => {
    noteTrusted('farmer')
    calls.check.mockResolvedValue({ available: true, who: '+91 ••••••3210' })
    calls.tapIn.mockResolvedValue(person('farmer'))
    open('farmer')
    expect(await screen.findByText(t('authDeviceAs').replace('{who}', '+91 ••••••3210'))).toBeInTheDocument()
    await userEvent.click(await oneTap())
    await waitFor(() => expect(calls.tapIn).toHaveBeenCalledWith('browser-1', 'en', 'farmer'))
    expect(calls.check).toHaveBeenCalledTimes(1)
  })

  it('is not read again once that trust has ended', async () => {
    noteTrusted('farmer')
    calls.check.mockResolvedValue({ available: false })
    const first = open('farmer')
    expect(await screen.findByText(t('authDeviceHow'))).toBeInTheDocument()
    first.unmount()
    open('farmer')
    expect(await screen.findByText(t('authDeviceTry'))).toBeInTheDocument()
    expect(calls.check).toHaveBeenCalledTimes(1)
  })

  it('says how to set it up when it was never trusted, and leaves the code', async () => {
    calls.check.mockResolvedValue({ available: false })
    open('farmer')
    await userEvent.click(await oneTap())
    expect(await screen.findByText(t('authDeviceHow'))).toBeInTheDocument()
    expect(calls.tapIn).not.toHaveBeenCalled()
    expect(screen.getByLabelText(t('authIdentifier'))).toBeInTheDocument()
  })

  it('is trusted when they tick it, after the code, and a failure leaves them signed in', async () => {
    calls.login.mockResolvedValue(person('farmer'))
    calls.trust.mockRejectedValue(new ApiError(0, 'offline'))
    open('farmer')
    await withCode()
    await userEvent.click(await trustBox())
    expect(calls.trust).not.toHaveBeenCalled()
    await enterCode(t('authSendCode'))
    await waitFor(() => expect(calls.trust).toHaveBeenCalledWith('browser-1', 'en'))
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('Sunita Bhoyar'))
  })

  it('that cannot be recognised says so at the tick', async () => {
    calls.deviceId.mockResolvedValue(undefined)
    open('farmer')
    await withCode()
    await userEvent.click(await trustBox())
    expect(await screen.findByText(t('deviceUnreadable'))).toBeInTheDocument()
    expect(await trustBox()).not.toBeChecked()
  })
})

describe("an officer's browser", () => {
  it('is checked as the tab opens, says whose account, and signs in with one tap', async () => {
    calls.check.mockResolvedValue({ available: true, who: 'k•••@kvk.org.in' })
    calls.tapIn.mockResolvedValue(person('expert'))
    open('expert')
    expect(await screen.findByText(t('authDeviceAs').replace('{who}', 'k•••@kvk.org.in'))).toBeInTheDocument()
    await userEvent.click(await oneTap())
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('S. Kale'))
    expect(calls.tapIn).toHaveBeenCalledWith('browser-1', 'en', 'expert')
  })

  it('goes with the code, so a sign-in from a new one can be reported', async () => {
    calls.check.mockResolvedValue({ available: false })
    calls.login.mockResolvedValue(person('expert'))
    open('expert')
    expect(await screen.findByText(t('authDeviceHow'))).toBeInTheDocument()
    await withCode()
    await enterCode(t('authSendCode'))
    await waitFor(() => expect(calls.login).toHaveBeenCalledWith('c1', '123456', 'expert', 'en', 'browser-1'))
    expect(calls.otp.mock.calls[0][0]).toMatchObject({ device: 'browser-1' })
    expect(calls.trust).not.toHaveBeenCalled()
  })

  it('keeps the button when there is no signal, and drops it when trust has ended', async () => {
    calls.check.mockResolvedValue({ available: true, who: 'k•••@kvk.org.in' })
    calls.tapIn.mockRejectedValueOnce(new ApiError(0, 'offline')).mockRejectedValueOnce(new ApiError(401, 'Use a code.'))
    open('expert')
    await screen.findByText(t('authDeviceAs').replace('{who}', 'k•••@kvk.org.in'))
    await userEvent.click(await oneTap())
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    await userEvent.click(await oneTap())
    expect(await screen.findByText('Use a code.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: new RegExp(t('authDeviceSignIn')) })).not.toBeInTheDocument()
  })

  it('is not carried over to the farmer tab', async () => {
    calls.check.mockResolvedValue({ available: true, who: 'k•••@kvk.org.in' })
    open('expert')
    await screen.findByText(t('authDeviceAs').replace('{who}', 'k•••@kvk.org.in'))
    await userEvent.click(screen.getByRole('tab', { name: t('authFarmer') }))
    expect(screen.queryByText(/kvk\.org\.in$/)).not.toBeInTheDocument()
    await withCode()
    await enterCode(t('authSendCode'))
    expect(calls.otp.mock.calls[0][0].device).toBeUndefined()
    expect(calls.check).toHaveBeenCalledTimes(1)
  })
})

describe('an officer signing up', () => {
  it('gives a title and a name of letters, picks from the lists, and can trust the browser', async () => {
    calls.signup.mockResolvedValue(person('expert'))
    open('expert', <SignupExpert />)
    const next = () => userEvent.click(screen.getByRole('button', { name: t('authNext') }))
    const type = async (key: Parameters<typeof t>[0], v: string) =>
      userEvent.type(screen.getByLabelText(t(key)), v)

    await userEvent.type(await screen.findByLabelText(t('authName')), 'S. Kale 9')
    await type('authMobile', '9876543210')
    await type('authWorkEmail', 'kale@kvk.org.in')
    await next()
    expect(screen.getByText(t('authLettersOnly'))).toBeInTheDocument()     // ours: letters only
    expect(screen.getByText(t('authPickOne'))).toBeInTheDocument()         // theirs: a title
    await userEvent.type(screen.getByLabelText(t('authName')), '{Backspace}{Backspace}')
    await userEvent.selectOptions(screen.getByLabelText(t('authSalutation')), 'dr')
    await next()

    await userEvent.type(await screen.findByLabelText(t('authOrganisation')), 'KVK Sakoli')
    await type('authEmployeeId', 'K-12')
    await type('authExperience', '8')
    await userEvent.selectOptions(screen.getByLabelText(t('authQualification')), 'other')
    await next()
    expect(screen.getByLabelText(t('authQualificationOther'))).toHaveAttribute('aria-invalid', 'true')
    await type('authQualificationOther', 'M.Sc. Botany')
    await next()

    await userEvent.type(await screen.findByLabelText(t('authOfficeAddress')), 'Main road, Sakoli')
    await type('authPincode', '441802')
    await type('authReportingName', 'R. Patil')
    await type('authReportingDesignation', 'Head')
    await type('authReportingContact', '9876500000')
    await next()

    await userEvent.selectOptions(await screen.findByLabelText(t('authState')), 'Maharashtra')
    await userEvent.click(screen.getByRole('button', { name: 'Bhandara' }))
    expect(screen.getByRole('button', { name: `${t('authRemoveField')}: Bhandara` })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Rice' }))
    await userEvent.click(screen.getByRole('button', { name: new RegExp(t('authPickSpecialities')) }))
    await userEvent.click(screen.getByRole('button', { name: 'Entomology' }))
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Entomology' })).not.toBeInTheDocument()
    await next()

    expect(await screen.findByText('Dr. S. Kale')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: t('authDeclarationAgree') }))
    await userEvent.click(await trustBox())
    await enterCode(t('authSendCodeTo').replace('{to}', 'kale@kvk.org.in'))
    await waitFor(() => expect(calls.trust).toHaveBeenCalledWith('browser-1', 'en'))
    expect(calls.signup.mock.calls[0][0]).toMatchObject({
      name: 'S. Kale', salutation: 'dr', device: 'browser-1', qualification: 'other',
      qualification_other: 'M.Sc. Botany', districts: ['Bhandara'], specialities: ['entomology'], speciality_other: null,
    })
    expect(calls.otp.mock.calls[0][0]).toMatchObject({ device: 'browser-1' })
  })
})
