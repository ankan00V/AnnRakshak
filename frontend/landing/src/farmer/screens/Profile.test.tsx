// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { Me } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Profile from './Profile'

// Two things on this screen exist only for some farmers, so the demo account
// never shows them: the SMS switch (only where the server can send SMS) and
// the card that confirms an email typed at an SMS sign-up.
const t = makeT('en')
let me: Me
const saveProfile = vi.fn()
const addEmail = vi.fn()
const verifyEmail = vi.fn()
const addPhone = vi.fn()
const verifyPhone = vi.fn()
const farms = vi.fn()
const myDevices = vi.fn()
const deviceTrust = vi.fn()
const untrustDevice = vi.fn()

vi.mock('../../auth/device', () => ({ deviceId: async () => 'phone-1' }))

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => me,
      farms: (...a: unknown[]) => farms(...a),
      crops: async () => [],
      myDevices: (...a: unknown[]) => myDevices(...a),
      deviceTrust: (...a: unknown[]) => deviceTrust(...a),
      untrustDevice: (...a: unknown[]) => untrustDevice(...a),
      saveProfile: (...a: unknown[]) => saveProfile(...a),
      addEmail: (...a: unknown[]) => addEmail(...a),
      verifyEmail: (...a: unknown[]) => verifyEmail(...a),
      addPhone: (...a: unknown[]) => addPhone(...a),
      verifyPhone: (...a: unknown[]) => verifyPhone(...a),
    },
  }
})

const farmer = (over: Partial<Me>): Me => ({
  id: 1, role: 'farmer', name: 'Asha Patil', phone: '+919876543210', email: null, lang: 'en', is_demo: false,
  email_pref: 'warnings', pending_email: null, sms_pref: 'warnings', sms_available: true, created_at: null,
  profile: { district: 'Bhandara', village: 'Lakhni' }, ...over,
}) as Me

function open() {
  return render(
    <MemoryRouter>
      <AuthProvider><FarmerProvider><Profile /></FarmerProvider></AuthProvider>
    </MemoryRouter>,
  )
}

const noPhones = { devices: [], recognised: true, can_trust: true, trust_days: 30 }

beforeEach(() => {
  saveProfile.mockReset()
  addEmail.mockReset()
  verifyEmail.mockReset()
  addPhone.mockReset()
  verifyPhone.mockReset()
  farms.mockReset()
  farms.mockResolvedValue([])
  myDevices.mockReset().mockResolvedValue(noPhones)
  deviceTrust.mockReset().mockResolvedValue({ trusted: true, days: 30 })
  untrustDevice.mockReset().mockResolvedValue({ untrusted: true })
  clearCache()
  sessionStorage.clear()
})

describe('the farmer profile', () => {
  it('lets a farmer turn SMS warnings off, where the server can send them', async () => {
    me = farmer({})
    saveProfile.mockImplementation(async (patch: Record<string, unknown>) => ({ ...me, ...patch }))
    open()
    const off = await screen.findByRole('radio', { name: t('smsOff') })
    expect(screen.getByRole('radio', { name: t('smsOn') })).toHaveAttribute('aria-checked', 'true')
    await userEvent.click(off)
    expect(saveProfile).toHaveBeenCalledWith({ sms_pref: 'off' })
  })

  it('offers no SMS switch where SMS cannot be sent', async () => {
    me = farmer({ sms_available: false })
    open()
    await screen.findByText(t('profileYou'))
    expect(screen.queryByText(t('smsTitle'))).not.toBeInTheDocument()
  })

  it('confirms an email given at an SMS sign-up with a code sent to it', async () => {
    me = farmer({ pending_email: 'asha@example.com' })
    addEmail.mockResolvedValue({ challenge_id: 'c9', channel: 'email', sent_to: 'a•••@example.com', expires_in: 300, resend_in: 30, digits: 6 })
    verifyEmail.mockResolvedValue(farmer({ email: 'asha@example.com', pending_email: null }))
    open()
    expect(await screen.findByText(t('emailConfirmBody').replace('{email}', 'asha@example.com'))).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: t('emailSendCode') }))
    // The address waiting on the account is the server's to use, not retyped.
    expect(addEmail).toHaveBeenCalledWith(null, 'en')
    await userEvent.type(await screen.findByLabelText(t('authEnterCode')), '123456')
    await userEvent.click(screen.getByRole('button', { name: t('emailConfirmBtn') }))
    expect(verifyEmail).toHaveBeenCalledWith('c9', '123456', 'en')
    // Confirmed: the card goes, and the address is shown as the account's.
    expect(await screen.findByText('asha@example.com')).toBeInTheDocument()
    expect(screen.queryByText(t('emailConfirmTitle'))).not.toBeInTheDocument()
  })

  it('shows the shared demo account without offering to change it', async () => {
    // One visitor's name used to greet the next: the demo is read, not written.
    me = farmer({ is_demo: true, name: 'Demo farmer', profile: { district: 'Bhandara', village: 'Demo' } })
    sessionStorage.setItem('ar.demo-tab', '1')   // the tab the demo was opened in
    open()
    expect(await screen.findByText(t('profileDemoTitle'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('profileSave') })).not.toBeInTheDocument()
    expect(screen.queryByLabelText(t('authName'))).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: t('profileDemoCta') })).toHaveAttribute('href', '/signup/farmer')
    const off = screen.getByRole('radio', { name: t('emailOff') })
    expect(off).toBeDisabled()
    await userEvent.click(off)
    expect(saveProfile).not.toHaveBeenCalled()
    // Nor may anybody's phone be trusted to open the account everyone shares.
    expect(screen.queryByText(t('deviceTitle'))).not.toBeInTheDocument()
    expect(myDevices).not.toHaveBeenCalled()
  })

  it('confirms a number typed at an email sign-up with a text sent to it', async () => {
    me = farmer({ phone: null, pending_phone: '+919876543210', email: 'asha@example.com' })
    addPhone.mockResolvedValue({ challenge_id: 'p1', channel: 'sms', sent_to: '+91 ••••••3210', expires_in: 300, resend_in: 30, digits: 6 })
    verifyPhone.mockResolvedValue(farmer({ phone: '+919876543210', pending_phone: null, email: 'asha@example.com' }))
    open()
    // Shown as the account's number, with no SMS switch until it is proved.
    expect(await screen.findByText(t('phoneConfirmTitle'))).toBeInTheDocument()
    expect(screen.queryByText(t('smsTitle'))).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: t('emailSendCode') }))
    expect(addPhone).toHaveBeenCalledWith('en')
    await userEvent.type(await screen.findByLabelText(t('authEnterCode')), '654321')
    await userEvent.click(screen.getByRole('button', { name: t('phoneConfirmBtn') }))
    expect(verifyPhone).toHaveBeenCalledWith('p1', '654321', 'en')
    expect(await screen.findByText(t('smsTitle'))).toBeInTheDocument()
    expect(screen.queryByText(t('phoneConfirmTitle'))).not.toBeInTheDocument()
  })

  it('shows a dash and a retry, not "0 fields", when the field list could not be fetched', async () => {
    me = farmer({})
    farms.mockRejectedValue(new ApiError(0, 'offline'))
    open()
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    const fields = screen.getByText(t('profileStatFields')).parentElement!
    expect(fields).toHaveTextContent('–')
    expect(fields).not.toHaveTextContent('0')
  })
})

describe('one-tap sign-in on a farmer\'s phone', () => {
  const trusted = { ...noPhones, devices: [{ id: 4, browser: 'Chrome on Android', first_seen: '2026-07-01T09:00:00',
    // Late evening in India: read as UTC it would be named a day late.
    last_seen: '2026-07-01T09:00:00', trusted_until: '2026-07-31T23:00:00', this: true }] }

  it('trusts this phone, then says until when and how to stop it', async () => {
    me = farmer({})
    myDevices.mockResolvedValueOnce(noPhones).mockResolvedValue(trusted)
    open()
    await userEvent.click(await screen.findByRole('button', { name: t('deviceTrustHere').replace('{n}', '30') }))
    expect(deviceTrust).toHaveBeenCalledWith('phone-1', 'en')
    expect(await screen.findByText(t('deviceUntil').replace('{on}', '31 Jul'))).toBeInTheDocument()
    myDevices.mockResolvedValue(noPhones)
    await userEvent.click(screen.getByRole('button', { name: `${t('deviceStop')}: ${t('deviceThis')}` }))
    expect(untrustDevice).toHaveBeenCalledWith(4)
    expect(await screen.findByRole('button', { name: t('deviceTrustHere').replace('{n}', '30') })).toBeInTheDocument()
  })

  it('offers no trust to a session that was not begun with a code', async () => {
    me = farmer({})
    myDevices.mockResolvedValue({ ...noPhones, can_trust: false })
    open()
    expect(await screen.findByText(t('deviceNeedsCode'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('deviceTrustHere').replace('{n}', '30') })).not.toBeInTheDocument()
  })

  it('says a failed list in the farmer\'s words, with a retry', async () => {
    me = farmer({})
    myDevices.mockRejectedValueOnce(new ApiError(500, 'Internal Server Error'))
    open()
    expect(await screen.findByText(t('errServer'))).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: t('retry') }))
    expect(await screen.findByRole('button', { name: t('deviceTrustHere').replace('{n}', '30') })).toBeInTheDocument()
    expect(screen.queryByText(t('errServer'))).not.toBeInTheDocument()
  })
})
