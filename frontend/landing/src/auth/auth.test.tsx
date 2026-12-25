// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { ApiError, UNAUTHORIZED } from '../api/client'
import type { Me } from '../api/types'
import { useAsync } from '../lib/hooks'
import { AuthProvider, useAuth } from './AuthContext'
import RequireRole from './RequireRole'

// The real client talks to the network on mount; the tests decide what it says.
const me = vi.fn()
const logout = vi.fn()
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return { ...real, api: { ...real.api, me: () => me(), logout: () => logout() } }
})

const FARMER: Me = {
  id: 1, role: 'farmer', name: 'Sunita Bhoyar', phone: '+919876543210',
  email: 'sunita@example.in', lang: 'mr', is_demo: false, farm_ids: [7],
  profile: { district: 'Bhandara', village: 'Mohadi' },
}

/** The address bar, so a test can assert where a redirect sent someone. */
function Where() {
  const { pathname, search } = useLocation()
  return <span data-testid="where">{pathname + search}</span>
}

function LogOutButton() {
  const { logout: signOut } = useAuth()
  return <button onClick={() => { void signOut() }}>Log out</button>
}

function app(start: string) {
  return render(
    <MemoryRouter initialEntries={[start]}>
      <AuthProvider>
        <Where />
        <Routes>
          <Route path="/" element={<p>Front page</p>} />
          <Route path="/login" element={<p>Sign in</p>} />
          <Route path="/app/*" element={
            <RequireRole role="farmer"><p>Your fields</p><LogOutButton /></RequireRole>
          } />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  me.mockReset()
  logout.mockReset()
})

describe('logging out', () => {
  it('forgets this browser without waiting for the server', async () => {
    // The fault this covers: the handler asked the server first and cleared
    // nothing until it answered, so on a weak signal the farmer's name and
    // fields stayed on screen after the tap — long enough to hand the phone
    // over still signed in.
    me.mockResolvedValue(FARMER)
    let answer: () => void = () => {}
    logout.mockReturnValue(new Promise<void>((resolve) => { answer = resolve }))

    app('/app')
    expect(await screen.findByText('Your fields')).toBeInTheDocument()
    localStorage.setItem('ar.farm', '7')

    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))

    // Still nothing back from the server.
    expect(logout).toHaveBeenCalledOnce()
    await waitFor(() => expect(screen.queryByText('Your fields')).not.toBeInTheDocument())
    expect(localStorage.getItem('ar.me')).toBeNull()
    expect(localStorage.getItem('ar.farm')).toBeNull()

    answer()
  })

  it('lands on the front page, not the sign-in screen', async () => {
    me.mockResolvedValue(FARMER)
    logout.mockResolvedValue(undefined)

    app('/app')
    expect(await screen.findByText('Your fields')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))

    expect(await screen.findByText('Front page')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/')
  })

  it('still sends an expired session to sign-in, keeping where it was going', async () => {
    // The other half of the same rule: somebody who never signed in, or whose
    // session ran out, was trying to reach a page and should get it back.
    me.mockRejectedValue(new ApiError(401, 'Please sign in.'))

    app('/app/scan')

    expect(await screen.findByText('Sign in')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/login?role=farmer&next=%2Fapp%2Fscan')
  })

  it('offers sign-in again after a log-out, rather than the front page for ever', async () => {
    me.mockResolvedValue(FARMER)
    logout.mockResolvedValue(undefined)

    const { unmount } = app('/app')
    expect(await screen.findByText('Your fields')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    expect(await screen.findByText('Front page')).toBeInTheDocument()
    unmount()

    // A fresh load with no session is not a log-out: the destination is kept.
    me.mockRejectedValue(new ApiError(401, 'Please sign in.'))
    app('/app/scan')
    expect(await screen.findByText('Sign in')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('next=%2Fapp%2Fscan')
  })
})

describe('a demo account', () => {
  const DEMO: Me = { ...FARMER, id: 99, name: 'Demo farmer', is_demo: true }

  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
  })

  it('ends when the tab it was started in is gone, though the browser kept its cookie', async () => {
    // Closing a tab (or a window, on a Mac) keeps a session cookie; the demo
    // must not come back signed in in a new tab or a restored browser.
    me.mockResolvedValue(DEMO)
    logout.mockResolvedValue(undefined)
    app('/app')
    expect(await screen.findByText('Front page')).toBeInTheDocument()
    expect(logout).toHaveBeenCalledOnce()
    expect(localStorage.getItem('ar.me')).toBeNull()
  })

  it('stays for as long as its own tab is open, and is never remembered', async () => {
    sessionStorage.setItem('ar.demo-tab', '1')
    me.mockResolvedValue(DEMO)
    app('/app')
    expect(await screen.findByText('Your fields')).toBeInTheDocument()
    expect(logout).not.toHaveBeenCalled()
    expect(localStorage.getItem('ar.me')).toBeNull()
  })
})

describe('a request turned away while nobody is signed in', () => {
  // A screen asks again whenever a session ends (lib/hooks.ts). If a 401 to a
  // visitor, who has no session to end, counted as one ending, a screen whose
  // own request is the 401 would ask, be turned away, and ask again for ever.
  function Asks({ fn }: { fn: () => Promise<string> }) {
    const q = useAsync(() => fn(), [])
    return <p>{q.error ? 'turned away' : 'asking'}</p>
  }

  it('is asked once, not round in a loop', async () => {
    localStorage.clear()
    me.mockRejectedValue(new ApiError(401, 'Please sign in.'))
    const fn = vi.fn(async () => {
      window.dispatchEvent(new Event(UNAUTHORIZED))
      throw new ApiError(401, 'Please sign in.')
    })
    render(
      <MemoryRouter>
        <AuthProvider><Asks fn={fn} /></AuthProvider>
      </MemoryRouter>,
    )
    expect(await screen.findByText('turned away')).toBeInTheDocument()
    await new Promise((r) => setTimeout(r, 50))
    // Once on opening, and at most once more when the visitor's own "who am
    // I?" came back 401 and cleared whatever the phone kept.
    expect(fn.mock.calls.length).toBeLessThanOrEqual(2)
  })
})
