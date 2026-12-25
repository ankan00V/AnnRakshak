// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, UNAUTHORIZED } from '../api/client'
import { noteTrusted } from './trusted'
import type { Me } from '../api/types'
import { clearCache } from '../lib/hooks'
import { LANG_KEY } from '../lib/i18n'
import { clearOutbox, dropExpired } from '../lib/outbox'
import { forgetPush, pushEndpoint, pushFarm } from '../lib/push'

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

/** What a phone keeps of an account outside the screen — notifications on the
 *  lock screen, photographs waiting for signal — that the person now signing
 *  in may not see. A family or village phone changes hands: the push belongs
 *  to the browser, not to whoever is signed in, and a waiting photo is someone
 *  else's field. `farms` are the fields that stay (none, on a log-out). */
function leaveOnly(farms: number[]) {
  void dropOthersPush(farms)
  void clearOutbox((q) => farms.includes(q.farmId)).catch(() => undefined)
}

/** What the screens kept: the answers, the name, the field that was open. */
function forgetScreens() {
  clearCache()
  remember(null)
  demoTab(false)
  try {
    localStorage.removeItem('ar.farm')
  } catch {
    /* private mode */
  }
}

/** Everything this phone holds of an account that has just been erased. The
 *  same as a log-out leaves, and waited for: the farmer is told their details
 *  are gone, and the photographs waiting for signal are on this phone alone.
 *  They used to stay until somebody else signed in. */
export async function forgetAccountHere(): Promise<void> {
  forgetScreens()
  noteTrusted(null)   // not in forgetScreens: leaving the demo keeps the owner's
  await Promise.allSettled([clearOutbox(), forgetPush()])
}

/** Stop the lock-screen alerts unless they are for one of `farms`. A browser
 *  that turned notifications on before it remembered whose field they were
 *  for has a subscription and no farm: nobody can say it is this farmer's,
 *  so it goes too, and they turn it back on in one tap. */
async function dropOthersPush(farms: number[]) {
  const theirs = pushFarm()
  const others = theirs != null ? !farms.includes(theirs) : (await pushEndpoint()) != null
  if (others) await forgetPush()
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
  // A photo past its three days goes whether or not anybody is signed in: the
  // outbox that would drop it only runs once somebody is.
  useEffect(() => { void dropExpired().catch(() => undefined) }, [])
  const [signedOut, setSignedOut] = useState(false)
  // Bumped by sign-in and log-out: an answer to /me asked before either is
  // about a session that no longer exists and must not overwrite the new one.
  const epoch = useRef(0)
  // Who is signed in, for the expiry listener below, which is set up once.
  const signedIn = useRef(me)
  useEffect(() => { signedIn.current = me }, [me])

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
    // An expired session takes the screens' data, but not the lock-screen
    // alerts or the photographs waiting for signal: a farmer's warnings must
    // not stop because a cookie ran out, nor their photos be lost with it.
    // Those wait for the next sign-in, which keeps them if it is the same
    // farmer and drops them if it is not (leaveOnly). Only a log-out ends
    // them at once.
    const expired = () => {
      // Nobody signed in: there is no session to end, and its data went when
      // it did. Clearing again would only make every screen still up ask
      // again (lib/hooks.ts), and a screen whose request is the 401 would ask
      // round in a loop.
      if (signedIn.current === null) return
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
    leaveOnly(m.farm_ids ?? [])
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
    // Signing out ends one tap here too. Leaving the demo does not: the trust
    // is the phone's owner's, and the server keeps it as well.
    if (!signedIn.current?.is_demo) noteTrusted(null)
    forgetScreens()
    setSignedOut(true)
    setMe(null)
    // The push address is read on the phone and handed to the log-out itself,
    // which drops it while the session can still prove the farm is theirs;
    // the browser then stops listening whatever the server says.
    const endpoint = await pushEndpoint()
    void clearOutbox().catch(() => undefined)
    await Promise.allSettled([api.logout(endpoint), forgetPush()])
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
