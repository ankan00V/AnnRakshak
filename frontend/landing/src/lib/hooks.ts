// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

// The last answer per request, so going back to a screen or a language shows
// at once while it refreshes. Cleared on sign-in and sign-out.
const CACHE = new Map<string, unknown>()
// When the server gave each of those answers, so a screen that could not reach
// it can say how old what it is showing is.
const WHEN = new Map<string, number>()
/** Bumped every time the cache is cleared — that is, every sign-in and
 *  sign-out. An answer that set off before the bump belongs to the session that
 *  has gone: kept, a slow home screen arriving after a log-out wrote the last
 *  farmer's field back onto the phone for the next one, for three days. */
let generation = 0

/** The requests that are also written to this phone.
 *
 *  The farmer who needs this app most is the one standing where there is no
 *  signal, and the map above dies with the tab: before this, an app opened
 *  offline had the shell, the farmer's session, and nothing to put on the
 *  screen but its own error. These three are what the morning asks for — the
 *  home screen, the field checks and the weather — and each is kept exactly as
 *  the server sent it, so what comes back is what was on screen yesterday and
 *  never a guess assembled from pieces. Nothing else is kept: the answer to a
 *  photograph must be the live one or an honest failure, and no part of the
 *  officer console is read in a field. */
const KEPT = ['home:', 'alerts:', 'weather:']
const STORE = 'ar.last.v1:'
/** Older than this and a saved answer is not worth putting on screen. Last
 *  week's "today's field checks" are not today's, and the honest screen is then
 *  the empty one with a retry on it rather than a page a farmer might act on. */
const KEEP_MS = 3 * 864e5

type Saved<T> = { at: number; data: T }

const kept = (key: string) => KEPT.some((p) => key.startsWith(p))

/** This phone's copy of a request, dropped if it has aged out. */
function load<T>(key: string): Saved<T> | null {
  if (!kept(key)) return null
  try {
    const raw = localStorage.getItem(STORE + key)
    if (raw === null) return null
    const saved = JSON.parse(raw) as Saved<T>
    if (typeof saved?.at !== 'number' || Date.now() - saved.at > KEEP_MS) {
      localStorage.removeItem(STORE + key)
      return null
    }
    return saved
  } catch {
    // Unreadable, or written by a version that shaped it differently: absent.
    return null
  }
}

/** Keep a fresh answer on this phone, and say when it arrived. */
function save(key: string, data: unknown): number {
  const at = Date.now()
  if (!kept(key)) return at
  try {
    localStorage.setItem(STORE + key, JSON.stringify({ at, data }))
  } catch {
    // Private mode, or the quota is full. Showing this answer matters more than
    // keeping it, so a write that fails is not a failure the farmer hears about.
  }
  return at
}

/** The cached answer for a request, pulling this phone's copy into memory the
 *  first time the key is asked for. */
function recall<T>(key: string): { data: T; at: number | null } | null {
  if (CACHE.has(key)) return { data: CACHE.get(key) as T, at: WHEN.get(key) ?? null }
  const saved = load<T>(key)
  if (!saved) return null
  CACHE.set(key, saved.data)
  WHEN.set(key, saved.at)
  return { data: saved.data, at: saved.at }
}

/** Answers older than this moment are not fresh, whatever their age: something
 *  was written since (lib/../api/client.ts marks every successful write) or the
 *  server pushed news. A screen with a freshness window refetches them. */
let staleBefore = 0

/** Everything on screen may be out of date now: a write went through, or an
 *  event said the server's side changed. The answers stay on screen; only
 *  the freshness window (useAsync's `freshMs`) stops covering them. */
export const markStale = () => {
  staleBefore = Date.now()
}

function fresh(key: string, freshMs: number): boolean {
  const at = WHEN.get(key)
  return CACHE.has(key) && at != null && at > staleBefore && Date.now() - at < freshMs
}

/** A request in flight, shared by every screen that asks for the same key
 *  while it is out. `users` counts those screens. `parting` is the timer that
 *  cancels it once the last of them has gone (see LINGER_MS). */
type Flight = {
  promise: Promise<unknown>
  controller: AbortController
  users: number
  parting: ReturnType<typeof setTimeout> | null
  /** When it left. A write since then is not in its answer. */
  asked: number
}
const INFLIGHT = new Map<string, Flight>()

/** How long a named request keeps going after the last screen waiting on it
 *  has gone, before it is cancelled.
 *
 *  Moving from one farmer tab to the next unmounts the old screen before the
 *  new one mounts, so for a moment nobody is waiting on /home even though the
 *  very next screen wants it. Cancelling right then threw away a half-loaded
 *  answer and started again from nothing; on 2G, where /home takes longer
 *  than a farmer stays on a tab, it was never cached at all. Kept going this
 *  long, the next screen joins it, and a farmer who has really left stops
 *  paying for it soon after. */
export const LINGER_MS = 10_000

function cancel(key: string | undefined, f: Flight) {
  if (f.parting !== null) clearTimeout(f.parting)
  f.parting = null
  f.controller.abort()
  if (key !== undefined && INFLIGHT.get(key) === f) INFLIGHT.delete(key)
}

/** Start `fn`, or join the request already out under `key`. Whatever arrives
 *  is cached once, here, for every screen that asked. `fresh`: start a new
 *  request even if one is out — a reload after a write must not be answered
 *  by a request that left before the write. */
function fly<T>(key: string | undefined, fn: (signal: AbortSignal) => Promise<T>, fresh: boolean) {
  const out = key !== undefined ? INFLIGHT.get(key) : undefined
  let f = !fresh && out && out.asked >= staleBefore ? out : undefined
  if (!f) {
    // A reload replaces the request under this key. One that nobody is
    // waiting on any more would only come back after it with older news.
    if (out && out.users === 0) cancel(key, out)
    const controller = new AbortController()
    const asked = Date.now()
    const flight: Flight = { promise: Promise.resolve(), controller, users: 0, parting: null, asked }
    const born = generation
    flight.promise = fn(controller.signal).then((d) => {
      // Not kept if it was cancelled, or if it was asked by a session that has
      // since ended (clearCache bumped the generation): a slow answer arriving
      // after a log-out must not be written back for whoever signs in next.
      if (key !== undefined && !controller.signal.aborted && born === generation) {
        CACHE.set(key, d)
        save(key, d)
        // Stamped with when it was asked: an answer that left before a photo or
        // spray was saved does not have it, however late it arrives.
        WHEN.set(key, asked)
      }
      return d
    }).finally(() => {
      if (flight.parting !== null) clearTimeout(flight.parting)
      flight.parting = null
      if (key !== undefined && INFLIGHT.get(key) === flight) INFLIGHT.delete(key)
    })
    if (key !== undefined) INFLIGHT.set(key, flight)
    f = flight
  }
  const mine = f
  mine.users += 1
  // Someone came back for it before it was cancelled.
  if (mine.parting !== null) clearTimeout(mine.parting)
  mine.parting = null
  let left = false
  const release = () => {
    if (left) return
    left = true
    mine.users -= 1
    if (mine.users > 0) return
    // An unnamed request can never be joined, so nothing is gained by waiting.
    if (key === undefined) cancel(key, mine)
    else mine.parting = setTimeout(() => { if (mine.users === 0) cancel(key, mine) }, LINGER_MS)
  }
  return { promise: mine.promise as Promise<T>, release }
}

/** Screens to tell when a session ends (clearCache), so each one still on
 *  screen asks again under the new one. Without this a screen that outlived
 *  the change was left with nothing: the sign-up page's own options request,
 *  set off just before the visitor's first "who am I?" came back 401 and
 *  cleared the cache, was cancelled or its answer dropped, and the form never
 *  learned that codes can go by SMS, or which person check to show. */
const ENDED = new Set<() => void>()
const onSessionEnd = (changed: () => void) => {
  ENDED.add(changed)
  return () => { ENDED.delete(changed) }
}
const currentGeneration = () => generation

/** Forget every answer, in memory and on this phone. A farmer's home screen is
 *  their own; it must not be waiting here for whoever signs in next. */
export const clearCache = () => {
  generation += 1
  CACHE.clear()
  WHEN.clear()
  for (const [k, f] of [...INFLIGHT]) cancel(k, f)
  ENDED.forEach((f) => f())
  try {
    const mine: string[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k?.startsWith(STORE)) mine.push(k)
    }
    // Collected first: removing while walking the list moves the rest along.
    for (const k of mine) localStorage.removeItem(k)
  } catch {
    /* private mode: nothing was ever written */
  }
}

/** `key` (optional) names the request, e.g. ['home', farmId, lang].join(':').
 *  `savedAt` is when the answer now on screen came from the server, which for
 *  a kept request may be a previous day; a screen pairs it with `error` to say
 *  that what it is showing is the last known and not the current.
 *
 *  Screens asking for the same key at once share one request, and a screen
 *  that goes away gives up its share: a named request is cancelled once
 *  nobody has come back for it within LINGER_MS (`fn` is handed the signal). `freshMs`
 *  lets a screen opened within that long of the last answer show it without
 *  asking again — unless anything was written since (markStale). `reload()`
 *  always asks. */
export function useAsync<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[], key?: string,
                            opts: { freshMs?: number } = {}) {
  const [data, setData] = useState<T | null>(() => (key !== undefined ? recall<T>(key)?.data ?? null : null))
  const [error, setError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const seq = useRef(0)
  const shown = useRef(key)
  const release = useRef<(() => void) | null>(null)
  const freshMs = opts.freshMs
  // A session that ends while this screen is up re-runs the request below.
  const session = useSyncExternalStore(onSessionEnd, currentGeneration)
  const shownSession = useRef(session)

  const run = useCallback((force: boolean) => {
    const id = ++seq.current
    const cached = key !== undefined ? recall<T>(key) : null
    if (cached) setData(cached.data)
    // A new key (another language, another farm) with nothing cached: drop the
    // old data rather than keep showing it — a slow or failed fetch must never
    // leave the previous language on screen. A reload of the same key keeps it.
    // Nor is an answer given to a session that has since ended kept on screen.
    else if (key !== shown.current || session !== shownSession.current) setData(null)
    shown.current = key
    shownSession.current = session
    setError(null)
    release.current?.()
    release.current = null
    // Opened again within the window, with nothing written since: what is on
    // screen is what the server would say. On 2G every tab tap reissued the
    // heaviest farmer request while its answer was already showing.
    if (!force && cached && key !== undefined && freshMs && fresh(key, freshMs)) {
      setLoading(false)
      return
    }
    setLoading(!cached)
    const born = generation
    const flight = fly(key, fn, force)
    release.current = flight.release
    flight.promise
      .then((d) => {
        if (born !== generation) return   // asked by a session that has since ended
        if (id === seq.current) setData(d)
      })
      // A request cancelled because its session ended is not an error: the
      // screen has already asked again (`session` below).
      .catch((e) => born === generation && id === seq.current && setError(e))
      .finally(() => {
        if (id !== seq.current || born !== generation) return
        setLoading(false)
        release.current = null
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, key, freshMs, session])

  useEffect(() => {
    run(false)
    return () => {
      seq.current += 1          // whatever arrives now is for a screen that has gone
      release.current?.()
      release.current = null
    }
  }, [run])

  const reload = useCallback(() => run(true), [run])
  return { data, error, loading, savedAt: key !== undefined ? WHEN.get(key) ?? null : null, reload, setData }
}

export function usePersistent<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(key)
      return raw === null ? initial : (JSON.parse(raw) as T)
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* private mode: keep in memory only */
    }
  }, [key, value])
  return [value, setValue] as const
}

/** True while the window is at least `px` wide (Tailwind's lg is 1024). The
 *  farmer app is designed for a phone; wide screens get a layout of their own
 *  only where a screen reads better in two columns, and the phone layout —
 *  order included — is left exactly as it is. */
export function useWide(px = 1024): boolean {
  const query = `(min-width: ${px}px)`
  const [wide, setWide] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = () => setWide(m.matches)
    on()
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [query])
  return wide
}

/** True when this device can be carried into the field with its camera pointed
 *  at a plant — a phone or a tablet. A laptop has a camera too, but it faces
 *  the person and the crop is outside, so the live walk is offered there as a
 *  video the farmer already filmed. The primary pointer tells the two apart;
 *  either way both routes stay on the screen, so a wrong guess costs a tap. */
export function useCarryable(): boolean {
  const query = '(pointer: coarse)'
  const [coarse, setCoarse] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = () => setCoarse(m.matches)
    on()
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return coarse && typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia
}

/** One ticking clock per interval, shared by everything reading it. */
type Clock = { now: number; subs: Set<() => void>; id: number | null }
const CLOCKS = new Map<number, Clock>()

function clock(everyMs: number): Clock {
  let c = CLOCKS.get(everyMs)
  if (!c) {
    c = { now: Date.now(), subs: new Set(), id: null }
    CLOCKS.set(everyMs, c)
  }
  return c
}

/** The time now, as of the last tick of an `everyMs` clock.
 *
 *  For anything drawn from how long ago something was, or how long is left —
 *  a case's "waiting 26 h", "late", "12 min left". Reading Date.now() while
 *  drawing gave a number that was right once and then froze until something
 *  else happened to redraw the row: an officer looking at a quiet queue saw a
 *  case that had gone past its time still marked as on time. This redraws the
 *  readers on every tick, and all of them read the same instant, so two rows
 *  never disagree about what time it is. */
export function useNow(everyMs = 60_000): number {
  const subscribe = useCallback((changed: () => void) => {
    const c = clock(everyMs)
    c.subs.add(changed)
    if (c.id == null) {
      c.id = window.setInterval(() => {
        c.now = Date.now()
        c.subs.forEach((f) => f())
      }, everyMs)
    }
    return () => {
      c.subs.delete(changed)
      if (!c.subs.size && c.id != null) {
        window.clearInterval(c.id)
        CLOCKS.delete(everyMs)
      }
    }
  }, [everyMs])
  return useSyncExternalStore(subscribe, () => clock(everyMs).now)
}
