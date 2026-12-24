// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, UNAUTHORIZED } from '../api/client'
import type { Me } from '../api/types'
import { clearCache } from '../lib/hooks'
import { LANG_KEY } from '../lib/i18n'

interface AuthState {
  me: Me | null
  loading: boolean
  /** After a successful login, sign-up or demo sign-in. */
  signIn: (me: Me) => void
  /** After the holder edits their own record, so every screen showing their
   *  name or their districts follows without a reload. */
  update: (me: Me) => void
  logout: () => Promise<void>
  /** True when the holder pressed Log out, as against a session that simply
   *  ran out. The first should land on the front page; the second should go
   *  to the sign-in screen holding the page they were trying to reach. */
  signedOut: boolean
}

const Ctx = createContext<AuthState | null>(null)
const ME_KEY = 'ar.me' // the last known account, so a phone with no signal still opens the app
/** Set in the tab a demo was started in. sessionStorage belongs to one tab and
 *  goes when it closes — unlike the demo's cookie, which a browser keeps until
 *  it quits (closing the window on a Mac does not), and hands back on restore. */
const DEMO_TAB = 'ar.demo-tab'

function demoTab(on?: boolean): boolean {
  try {
    if (on === true) sessionStorage.setItem(DEMO_TAB, '1')
    if (on === false) sessionStorage.removeItem(DEMO_TAB)
    return sessionStorage.getItem(DEMO_TAB) === '1'
  } catch {
    return false
  }
}

function remember(me: Me | null) {
  try {
    // A demo is never remembered: it is somebody looking around, not an account.
    if (me && !me.is_demo) localStorage.setItem(ME_KEY, JSON.stringify(me))
    else localStorage.removeItem(ME_KEY)
  } catch {
    /* private mode */
  }
}

function recalled(): Me | null {
  try {
    const raw = localStorage.getItem(ME_KEY)
    const me = raw ? (JSON.parse(raw) as Me) : null
    return me && !me.is_demo ? me : null
  } catch {
    return null
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  // A phone that was signed in opens straight into the app with the account it
  // remembers, and Home's own requests start at once instead of queueing
  // behind /me on a slow line. This is only which screens to draw: the server
  // still checks the session cookie on every request, and the check below
  // takes the account away the moment the server says it is not signed in.
  const [me, setMe] = useState<Me | null>(recalled)
  const [loading, setLoading] = useState(() => recalled() === null)
  const [signedOut, setSignedOut] = useState(false)
  // Bumped by sign-in and log-out: an answer to /me asked before either is
  // about a session that no longer exists and must not overwrite the new one.
  const epoch = useRef(0)

  useEffect(() => {
    const asked = epoch.current
    api.me()
      .then((m) => {
        if (epoch.current !== asked) return
        if (m.is_demo && !demoTab()) {
          // A demo session from a tab that has since closed, which the browser
          // kept the cookie of. A demo never outlives its tab: end it here and
          // start from the front page, as if it had been logged out.
          setMe(null)
          remember(null)
          clearCache()
          setSignedOut(true)
          void api.logout().catch(() => undefined)
          return
        }
        setMe(m)
        remember(m)
      })
      .catch((e: ApiError) => {
        if (epoch.current !== asked) return
        // Only the server saying "nobody is signed in" ends the session. No
        // signal (status 0) or a server fault (5xx) says nothing about it, so
        // the remembered account stays — the whole point of keeping it.
        if (e.status === 401) {
          // What the phone kept is one farmer's field, their problems and
          // their photographs; on a shared handset it must not outlive their
          // session just because it ended by expiring rather than by logging
          // out.
          setMe(null)
          remember(null)
          clearCache()
        }
      })
      .finally(() => {
        if (epoch.current === asked) setLoading(false)
      })
  }, [])

  useEffect(() => {
    const expired = () => {
      setMe(null)
      remember(null)
      clearCache()   // same reasoning as above: the session is gone, so is its data
    }
    window.addEventListener(UNAUTHORIZED, expired)
    return () => window.removeEventListener(UNAUTHORIZED, expired)
  }, [])

  const signIn = useCallback((m: Me) => {
    epoch.current += 1
    setLoading(false)
    clearCache()
    remember(m)
    demoTab(m.is_demo)
    try {
      // The farmer app reads these when it opens: their language, and their field
      // when they have exactly one (several: they pick).
      localStorage.setItem('ar.farm', JSON.stringify(m.farm_ids?.length === 1 ? m.farm_ids[0] : null))
      if (m.role === 'farmer') localStorage.setItem(LANG_KEY, JSON.stringify(m.lang))
    } catch {
      /* private mode */
    }
    setSignedOut(false)
    setMe(m)
  }, [])

  const logout = useCallback(async () => {
    // Forget this browser first, then tell the server. The other way round,
    // the screen keeps the farmer's name, their fields and the account menu
    // until the request comes back — which on a weak signal is long enough to
    // hand the phone over still signed in. Logging out is not a thing to make
    // somebody wait for, and it must not depend on the network answering.
    epoch.current += 1
    setLoading(false)
    clearCache()
    remember(null)
    demoTab(false)
    try {
      localStorage.removeItem('ar.farm')
    } catch {
      /* private mode */
    }
    setSignedOut(true)
    setMe(null)
    await api.logout().catch(() => undefined)
  }, [])

  const update = useCallback((m: Me) => {
    setMe(m)
    remember(m)
  }, [])

  return <Ctx.Provider value={{ me, loading, signIn, update, logout, signedOut }}>{children}</Ctx.Provider>
}

export function useAuth() {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth outside AuthProvider')
  return ctx
}
