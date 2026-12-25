// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Me, PendingOfficer, RosterOfficer } from '../../api/types'
import { AuthProvider, useAuth } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import { Toasts } from '../../ui/Toast'
import Officers from './Officers'
import Profile from './Profile'

// Nobody adds a district to their own record, a supervisor included; the
// supervisor who covers it adds an officer to it, by their sign-in email.
let me: Me
const grantDistricts = vi.fn()
const removeDistrict = vi.fn()
let staff: RosterOfficer[] = []
let waiting: Partial<PendingOfficer>[] = []
const myDevices = vi.fn()
const untrustDevice = vi.fn()
const deviceTrust = vi.fn()
const saveProfile = vi.fn()

// FingerprintJS reads the machine it runs on; here the id is just a name.
vi.mock('../../auth/device', () => ({ deviceId: async () => 'thisbrowser0000000' }))
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => me,
      pendingOfficers: async () => waiting,
      roster: async () => staff,
      workload: async () => ({ officers: [], open_total: 0, unassigned: 0 }),
      performance: async () => [],
      officeActions: async () => [],
      authOptions: async () => ({ departments: [], crops: [], specialities: [{ id: 'soil', name: 'Soil health' }, { id: 'other', name: 'Something else' }] }),
      places: async () => ({ states: [{ name: 'Maharashtra', districts: [{ name: 'Bhandara' }, { name: 'Pune' }] }] }),
      grantDistricts: (...a: unknown[]) => grantDistricts(...a),
      removeDistrict: (...a: unknown[]) => removeDistrict(...a),
      myDevices: (...a: unknown[]) => myDevices(...a),
      untrustDevice: (...a: unknown[]) => untrustDevice(...a),
      deviceTrust: (...a: unknown[]) => deviceTrust(...a),
      saveProfile: (...a: unknown[]) => saveProfile(...a),
    },
  }
})

const supervisor = (over: Partial<Me> = {}): Me => ({
  id: 7, role: 'expert', name: 'Dr. Kale', phone: null, email: 'kale@example.com', lang: 'en', is_demo: false,
  created_at: null, profile: { districts: ['Bhandara', 'Gondia'], state: 'Maharashtra', supervisor: true, verified: true }, ...over,
}) as unknown as Me

const show = (page: React.ReactNode) =>
  render(<MemoryRouter><AuthProvider><Toasts>{page}</Toasts></AuthProvider></MemoryRouter>)

beforeEach(() => {
  grantDistricts.mockReset()
  removeDistrict.mockReset()
  staff = []
  waiting = []
  for (const f of [myDevices, untrustDevice, deviceTrust, saveProfile]) f.mockReset()
  myDevices.mockResolvedValue({ devices: [], recognised: true, can_trust: false, trust_days: 30 })
  clearCache()
  sessionStorage.clear()
  localStorage.clear()
  me = supervisor()
})

it('adds an officer from elsewhere to a district this supervisor covers', async () => {
  grantDistricts.mockResolvedValue({ user_id: 9, name: 'S. Patil', districts: ['Gondia', 'Nagpur'], added: ['Gondia'] })
  show(<Officers />)
  await userEvent.type(await screen.findByRole('textbox', { name: /sign-in email/i }), 'patil@kvk.org.in')
  await userEvent.selectOptions(screen.getAllByRole('combobox', { name: /district/i }).at(-1)!, 'Gondia')
  await userEvent.click(screen.getByRole('button', { name: /add to gondia/i }))
  expect(grantDistricts).toHaveBeenCalledWith('patil@kvk.org.in', ['Gondia'])
  expect(await screen.findByText(/s\. patil now covers gondia/i)).toBeInTheDocument()
})

it('offers a supervisor only the districts already on their own record', async () => {
  show(<Profile />)
  expect(await screen.findByRole('button', { name: 'Bhandara' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Pune' })).not.toBeInTheDocument()
})

const officer = (over: Partial<RosterOfficer>): RosterOfficer => ({
  user_id: 9, name: 'S. Patil', email: 'patil@kvk.org.in', phone: null, designation: 'agri_officer', organisation: 'DAO',
  districts: ['Bhandara', 'Pune'], crops: [], specialities: [], supervisor: false, is_me: false,
  may_change: false, may_remove: ['Bhandara'], ...over,
})

it('takes an officer who also works elsewhere off this supervisor\'s district', async () => {
  // Their badge is not this supervisor's to take: another district is not
  // theirs. The one they cover is, and it used to have no button at all.
  staff = [officer({})]
  removeDistrict.mockResolvedValue({ user_id: 9, name: 'S. Patil', districts: ['Pune'], removed: 'Bhandara', verified: true, released: 1 })
  const ask = vi.fn().mockReturnValueOnce(false).mockReturnValue(true)
  vi.stubGlobal('confirm', ask)
  show(<Officers />)
  const off = await screen.findByRole('button', { name: /take s\. patil off bhandara/i })
  expect(screen.queryByRole('button', { name: /off pune/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /take the badge back/i })).not.toBeInTheDocument()
  await userEvent.click(off)
  expect(removeDistrict).not.toHaveBeenCalled()      // asked first, and the answer was no
  await userEvent.click(off)
  expect(ask.mock.lastCall?.[0]).toMatch(/open cases there go back/i)
  expect(removeDistrict).toHaveBeenCalledWith(9, 'Bhandara')
  expect(await screen.findByText(/no longer covers bhandara/i)).toBeInTheDocument()
  vi.unstubAllGlobals()
})

it('shows a sign-up by title, and by what they typed when the lists had no word for it', async () => {
  waiting = [{ user_id: 11, name: 'Meera Joshi', salutation_name: 'Dr.', designation: 'kvk_scientist', organisation: 'KVK Sakoli',
    employee_id: 'K-12', qualification: 'other', qualification_other: 'Ph.D. Nematology', speciality_other: 'Nematodes',
    experience_years: 9, districts: ['Bhandara'], crops: [] }]
  show(<Officers />)
  expect(await screen.findByText('Dr. Meera Joshi')).toBeInTheDocument()
  expect(screen.getByText('Ph.D. Nematology')).toBeInTheDocument()
  expect(screen.getByText('Nematodes')).toBeInTheDocument()
})

describe('an officer\'s own record', () => {
  const chrome = { id: 3, browser: 'Chrome on Windows', first_seen: '2026-11-02T09:00:00', last_seen: '2026-12-20T09:00:00',
    trusted_until: '2027-01-10T09:00:00', this: true }

  it('names a speciality the list does not have, and asks for it before saving', async () => {
    saveProfile.mockResolvedValue(me)
    show(<Profile />)
    await userEvent.click(await screen.findByRole('button', { name: /your specialities/i }))
    await userEvent.click(await screen.findByRole('button', { name: 'Something else' }))
    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled()
    await userEvent.type(screen.getByLabelText(/your other speciality/i), 'Nematodes')
    await userEvent.click(screen.getByRole('button', { name: /save/i }))
    expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({ specialities: ['other'], speciality_other: 'Nematodes' }))
  })

  it('lists the browsers and stops trusting one', async () => {
    myDevices.mockResolvedValueOnce({ devices: [chrome], recognised: true, can_trust: true, trust_days: 30 })
      .mockResolvedValue({ devices: [{ ...chrome, trusted_until: null }], recognised: true, can_trust: true, trust_days: 30 })
    untrustDevice.mockResolvedValue({ untrusted: true })
    show(<Profile />)
    expect(await screen.findByText('Chrome · Windows')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /trust this browser/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /stop trusting/i }))
    expect(untrustDevice).toHaveBeenCalledWith(3)
    expect(await screen.findByRole('button', { name: /trust this browser for 30 days/i })).toBeInTheDocument()
  })

  it('offers another try when the browsers cannot be read', async () => {
    myDevices.mockReset()
    myDevices.mockRejectedValueOnce(new Error('no')).mockResolvedValue({ devices: [chrome], recognised: true, can_trust: true, trust_days: 30 })
    show(<Profile />)
    await userEvent.click(await screen.findByRole('button', { name: /try again/i }))
    expect(await screen.findByText('Chrome · Windows')).toBeInTheDocument()
  })

  it('is read only for the shared demo officer, whose browsers are not asked about', async () => {
    me = supervisor({ is_demo: true })
    sessionStorage.setItem('ar.demo-tab', '1')
    // Drawn once somebody is signed in, as the console is (auth/RequireRole).
    const SignedIn = () => (useAuth().me ? <Profile /> : null)
    show(<SignedIn />)
    expect(await screen.findByText(/everyone shares this demo sign-in/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /your specialities/i })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /save|trust/i })).not.toBeInTheDocument()
    expect(myDevices).not.toHaveBeenCalled()
  })
})
