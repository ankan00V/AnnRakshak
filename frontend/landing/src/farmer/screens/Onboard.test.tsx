// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Me } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { isoDay } from '../../lib/dates'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import Onboard from './Onboard'

// Adding a field: the sowing date is the farmer's to give (a guess filled in
// for them was what every stage-keyed warning was built on), it cannot be a
// day that has not come, and a form opened by mistake can be closed.
const t = makeT('en')

const account = vi.hoisted(() => ({ demo: false }))

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => ({ id: 1, role: 'farmer', name: 'Asha', lang: 'en', is_demo: account.demo, profile: {} } as Me),
      farms: async () => [],
      places: async () => ({ states: [] }),
      crops: async () => [{ id: 'maize', name: 'Maize', photo_diagnosis: true, nursery_days: 0, stages: [] }],
    },
  }
})

function open() {
  return render(
    <MemoryRouter initialEntries={['/app/fields']}>
      <AuthProvider><FarmerProvider><Onboard /></FarmerProvider></AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => { clearCache(); account.demo = false; sessionStorage.clear() })

describe('adding a field', () => {
  it('leaves the sowing date empty, refuses tomorrow, and can be cancelled', async () => {
    open()
    await userEvent.click(await screen.findByRole('button', { name: t('registerFarm') }))
    const date = screen.getByLabelText(t('sowingDateOnly'), { selector: 'input' }) as HTMLInputElement
    expect(date.value).toBe('')
    expect(date.max).toBe(isoDay())
    const tomorrow = new Date()
    tomorrow.setDate(tomorrow.getDate() + 1)
    fireEvent.change(date, { target: { value: isoDay(tomorrow) } })
    expect(screen.getByRole('button', { name: t('save') })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: t('cancel') }))
    expect(screen.queryByLabelText(t('sowingDateOnly'), { selector: 'input' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('registerFarm') })).toBeInTheDocument()
  })

  it('offers the shared demo account a sign-up, not a field the server refuses', async () => {
    account.demo = true
    sessionStorage.setItem('ar.demo-tab', '1')
    open()
    expect(await screen.findByRole('link', { name: t('demoCta') })).toHaveAttribute('href', '/signup/farmer')
    expect(screen.queryByRole('button', { name: t('registerFarm') })).not.toBeInTheDocument()
  })
})
