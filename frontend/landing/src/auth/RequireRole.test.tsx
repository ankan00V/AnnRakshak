// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import RequireRole from './RequireRole'

const auth = { me: null as null | Record<string, unknown>, loading: false, signedOut: false, logout: vi.fn() }
vi.mock('./AuthContext', () => ({ useAuth: () => auth }))

function Where() {
  const { pathname, search } = useLocation()
  return <p data-testid="at">{pathname + search}</p>
}

function visit(as: Partial<typeof auth>) {
  Object.assign(auth, { me: null, loading: false, signedOut: false }, as)
  render(
    <MemoryRouter initialEntries={['/officer/queue?overdue=1']}>
      <Routes>
        <Route path="/officer/queue" element={<RequireRole role="expert"><p>the queue</p></RequireRole>} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>)
}

const person = (role: string) => ({ id: 1, role, name: 'Sunita', lang: 'en', is_demo: false, farm_ids: [7], profile: {} })

describe('a page for officers', () => {
  it('opens for an officer', () => {
    visit({ me: person('expert') })
    expect(screen.getByText('the queue')).toBeInTheDocument()
  })

  it('sends a session that ran out to sign in, and back to where it was', () => {
    visit({})
    expect(screen.getByTestId('at')).toHaveTextContent(`/login?role=expert&next=${encodeURIComponent('/officer/queue?overdue=1')}`)
  })

  it('sends somebody who logged out to the front page', () => {
    visit({ signedOut: true })
    expect(screen.getByTestId('at').textContent).toBe('/')
  })

  it('shows a farmer the way home and none of the page', () => {
    visit({ me: person('farmer') })
    expect(screen.queryByText('the queue')).not.toBeInTheDocument()
    expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toContain('/app')
  })
})
