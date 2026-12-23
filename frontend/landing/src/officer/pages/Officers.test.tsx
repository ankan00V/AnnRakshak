import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Me, RosterOfficer } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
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

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => me,
      pendingOfficers: async () => [],
      roster: async () => staff,
      workload: async () => ({ officers: [], open_total: 0, unassigned: 0 }),
      performance: async () => [],
      officeActions: async () => [],
      authOptions: async () => ({ departments: [], crops: [], specialities: [] }),
      places: async () => ({ states: [{ name: 'Maharashtra', districts: [{ name: 'Bhandara' }, { name: 'Pune' }] }] }),
      grantDistricts: (...a: unknown[]) => grantDistricts(...a),
      removeDistrict: (...a: unknown[]) => removeDistrict(...a),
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
