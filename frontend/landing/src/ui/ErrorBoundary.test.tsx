// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { resetCrashReports } from '../lib/crashReport'
import ErrorBoundary from './ErrorBoundary'

// One screen that breaks must not take the app with it, must be recoverable
// without a reload, and must be heard about without anybody ringing.

// Broken until a test mends it. (React draws a failing tree twice before it
// gives up on it, so "throw once" would never reach the boundary.)
let broken = false
function Bomb() {
  if (broken) throw new Error('Cannot read properties of undefined (farmer 9876543210)')
  return <p>screen drawn</p>
}

function Shell({ at = '/app/problem/42' }: { at?: string }) {
  return (
    <MemoryRouter initialEntries={[at]}>
      <nav><Link to="/app/alerts">Alerts tab</Link></nav>
      <Screens />
    </MemoryRouter>
  )
}

// What FarmerApp does: the screen under the menu has its own boundary, which
// starts over whenever the route changes.
function Screens() {
  const { pathname } = useLocation()
  return (
    <ErrorBoundary inline home="/app" resetKey={pathname}>
      <Routes>
        <Route path="/app/problem/:id" element={<Bomb />} />
        <Route path="/app/alerts" element={<p>alerts drawn</p>} />
      </Routes>
    </ErrorBoundary>
  )
}

const posted: Record<string, unknown>[] = []

beforeEach(() => {
  broken = false
  posted.length = 0
  resetCrashReports()
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url === '/api/client-errors') posted.push(JSON.parse(String(init.body)))
    return new Response(null, { status: 204 })
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('a screen that crashes', () => {
  it('leaves the rest of the app standing and can be left by its own menu', async () => {
    broken = true
    render(<Shell />)
    expect(await screen.findByRole('alert')).toHaveTextContent(/something went wrong/i)
    await userEvent.click(screen.getByRole('link', { name: 'Alerts tab' }))
    expect(await screen.findByText('alerts drawn')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('tries again without a reload first, and draws the screen if it now works', async () => {
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, pathname: '/app/problem/42', reload })
    broken = true
    render(<Shell />)
    const again = await screen.findByRole('button', { name: /try again/i })
    broken = false
    await userEvent.click(again)
    expect(await screen.findByText('screen drawn')).toBeInTheDocument()
    expect(reload).not.toHaveBeenCalled()
  })

  it('reloads only when asked, and only after trying again has failed once', async () => {
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, pathname: '/app/problem/42', reload })
    broken = true
    render(<Shell />)
    await userEvent.click(await screen.findByRole('button', { name: /try again/i }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(reload).not.toHaveBeenCalled()       // nothing reloads on its own
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it("sends Home to the farmer's own home, not the front page", async () => {
    broken = true
    render(<Shell />)
    expect(await screen.findByRole('link', { name: /go to the start/i })).toHaveAttribute('href', '/app')
  })

  it('is reported once, with the route reduced to its shape and no phone number', async () => {
    vi.stubGlobal('location', { ...window.location, pathname: '/app/problem/42' })
    broken = true
    render(<Shell />)
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({ route: '/app/problem/:id', lang: 'en' })
    expect(String(posted[0].message)).toContain('Cannot read properties of undefined')
    expect(JSON.stringify(posted[0])).not.toContain('9876543210')
  })
})

describe('the boundary around the whole app', () => {
  it("sends an officer back to the console, not to the farmers' front page", () => {
    vi.stubGlobal('location', { ...window.location, pathname: '/officer/cases/3' })
    broken = true
    render(<ErrorBoundary><Bomb /></ErrorBoundary>)
    expect(screen.getByRole('link', { name: /go to the start/i })).toHaveAttribute('href', '/officer')
  })
})
