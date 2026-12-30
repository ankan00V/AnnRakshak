// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import type { Driver, DriveStep, PopoverDOM } from 'driver.js'
import { Headphones } from 'lucide-react'
import { useAuth } from '../../auth/AuthContext'
import { useFarmer } from '../FarmerContext'
import { AFTER_VOICE_MS, NEW_ACCOUNT_DAYS, readingMs, TOUR_MUTED_KEY, TOUR_STEPS, tourSeenKey } from './steps'

// The spoken app tour. driver.js draws the spotlight and the card; this adds
// the voice — one clip per step in the farmer's language (public/tour, made by
// backend/make_tour_audio.py) — and the pace: left alone, a step stays until
// its voice has finished (or, muted, its reading time has passed) and then the
// tour moves on by itself, so a farmer who cannot read can simply listen.
// Next and Back work at any time.

const store = {
  get: (k: string) => { try { return localStorage.getItem(k) } catch { return null } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private mode */ } },
}

/** A step's target as it is drawn on this screen, if it is.
 *
 *  Parts of the app exist twice — the header's controls, the weather panel,
 *  the tabs — once laid out for a phone and once for a wide screen, with one
 *  of the two display:none and both carrying the same data-tour. Asked by
 *  selector, the page answers with the first in the document whether or not
 *  it is drawn; the tour then put its spotlight on an element with no size,
 *  which is the top-left corner of the screen, and its card in the middle of
 *  nowhere: Weather and Language on a laptop, Spray check and Alerts on a
 *  phone. An element that is not drawn has no boxes, so the first that has
 *  one is the one the farmer is looking at. */
const drawn = (target: string): Element | undefined =>
  [...document.querySelectorAll(`[data-tour="${target}"]`)].find((el) => el.getClientRects().length > 0)

const Ctx = createContext<{ start: () => void }>({ start: () => undefined })
export const useTour = () => useContext(Ctx)

export function TourProvider({ children }: { children: ReactNode }) {
  const { t, lang, farmId } = useFarmer()
  const { me } = useAuth()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const tour = useRef<Driver | null>(null)
  // One audio element for the whole tour: it is first played inside the tap
  // that started the tour, which is what lets phones (iOS above all) keep
  // playing each next clip without a fresh tap.
  const audio = useRef<HTMLAudioElement | null>(null)
  const muted = useRef(store.get(TOUR_MUTED_KEY) === '1')
  const where = useRef(pathname)
  useEffect(() => { where.current = pathname }, [pathname])
  // Answered (taken or put off) for this account, in this sitting. The answer
  // is also written down (seenKey); this is what redraws the screen for it.
  const [answeredFor, setAnsweredFor] = useState<string | null>(null)
  const [openedAt] = useState(() => Date.now())

  // The step on screen: its popover's parts, and a token so a late 'ended'
  // from a previous step's clip can never move the tour on.
  const live = useRef<{ pop?: PopoverDOM; token: number; timer?: number; done: boolean }>({ token: 0, done: false })

  const seenKey = tourSeenKey(me?.id)

  // A new account (or a demo one) is asked once, as soon as its farm opens.
  // Not without signal: the tour reads itself out from the network, and an
  // offer it cannot keep, made in a field with no bars, reads as broken. It
  // is made when the signal comes back instead.
  const [online, setOnline] = useState(() => navigator.onLine)
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => { window.removeEventListener('online', up); window.removeEventListener('offline', down) }
  }, [])
  // Worked out, not set from an effect: an effect that set it drew the screen
  // twice, once without the offer and once with it.
  const age = me?.created_at ? (openedAt - Date.parse(me.created_at)) / 864e5 : Infinity
  const asking = !!me && farmId != null && online && answeredFor !== seenKey
    && store.get(seenKey) !== '1' && (me.is_demo || age <= NEW_ACCOUNT_DAYS)

  // ...but not over the live field check. That screen takes the whole display
  // and the camera with it, and a farmer standing in their field with the phone
  // up is the one person who should not be handed a card about a tour. The ask
  // is held, not spent: it returns when they come back from the call.
  const onCall = pathname.startsWith('/app/live')

  const bar = (pct: number) => {
    const fill = live.current.pop?.wrapper.querySelector<HTMLElement>('.ar-tour-bar > span')
    if (fill) fill.style.width = `${Math.min(100, pct)}%`
  }

  /** The step's voice (or reading time) is over: move on by itself. Next is
   *  never locked — a farmer can skip ahead to the part they want. */
  const finish = useCallback((token: number) => {
    const s = live.current
    if (token !== s.token || s.done) return
    s.done = true
    bar(100)
    if (tour.current?.isLastStep()) return // the last step waits for Finish
    s.timer = window.setTimeout(() => { if (token === live.current.token) tour.current?.moveNext() }, AFTER_VOICE_MS)
  }, [])

  /** Play step `index`. `again` (sound toggled, or play again) keeps a step
   *  already heard unlocked — the farmer is never made to wait twice. */
  const speak = useCallback((index: number, again = false) => {
    const s = live.current
    window.clearTimeout(s.timer)
    const token = ++s.token
    if (!again) { s.done = false; bar(0) }
    const step = TOUR_STEPS[index]
    const a = audio.current
    const text = `${t(`tour_${step.id}_t`)} ${t(`tour_${step.id}_b`)}`
    const quiet = () => { // muted, or the clip will not play: wait the reading time instead
      if (live.current.done) return
      const began = performance.now(), ms = readingMs(text)
      const tick = () => {
        if (token !== live.current.token || live.current.done) return
        const pct = ((performance.now() - began) / ms) * 100
        bar(pct)
        if (pct >= 100) finish(token)
        else requestAnimationFrame(tick)
      }
      requestAnimationFrame(tick)
    }
    if (!a || muted.current) { a?.pause(); quiet(); return }
    a.pause()
    a.src = `/tour/${lang}/${step.id}.mp3`
    a.ontimeupdate = () => {
      if (token === live.current.token && !live.current.done && a.duration) bar((a.currentTime / a.duration) * 100)
    }
    a.onended = () => finish(token)
    a.onerror = () => { if (token === live.current.token) quiet() }
    void a.play().catch(() => { if (token === live.current.token) quiet() })
  }, [finish, lang, t])

  const stop = () => {
    live.current.token++
    window.clearTimeout(live.current.timer)
    audio.current?.pause()
  }

  const start = useCallback(() => {
    setAnsweredFor(seenKey)
    store.set(seenKey, '1')
    tour.current?.destroy()
    // Unlock audio inside this tap (see `audio` above).
    audio.current ??= new Audio()
    audio.current.src = `/tour/${lang}/welcome.mp3`
    if (!muted.current) void audio.current.play().catch(() => undefined)

    const steps: DriveStep[] = TOUR_STEPS.map((s) => ({
      // Undefined while it is not drawn, which driver.js reads as "not here
      // yet" and waits on; its own type only admits the found case.
      element: s.target ? (() => drawn(s.target!)) as () => Element : undefined,
      waitForElement: s.target ? 5000 : undefined,
      skipMissingElement: true, // a card that is not on screen (no weather yet) is skipped, not waited on forever
      disableActiveInteraction: !s.tap,
      advanceOnClick: Boolean(s.tap),
      popover: { title: t(`tour_${s.id}_t`), description: t(`tour_${s.id}_b`), side: s.side, align: 'center' },
    }))

    const controls = (pop: PopoverDOM, index: number) => {
      live.current.pop = pop
      const progress = document.createElement('div')
      progress.className = 'ar-tour-bar'
      progress.setAttribute('aria-hidden', 'true')
      progress.append(document.createElement('span'))
      const row = document.createElement('div')
      row.className = 'ar-tour-audio'
      const sound = document.createElement('button')
      const replay = document.createElement('button')
      const label = () => {
        sound.textContent = muted.current ? t('tourUnmute') : t('tourMute')
        sound.classList.toggle('ar-tour-playing', !muted.current)
        sound.setAttribute('aria-pressed', String(muted.current))
      }
      label()
      sound.onclick = () => {
        muted.current = !muted.current
        store.set(TOUR_MUTED_KEY, muted.current ? '1' : '0')
        label()
        speak(index, true)
      }
      replay.textContent = t('tourReplay')
      replay.onclick = () => {
        if (muted.current) { muted.current = false; store.set(TOUR_MUTED_KEY, '0'); label() }
        speak(index, true)
      }
      row.append(sound, replay)
      pop.footer.prepend(progress, row)
    }

    const run = async () => {
      // driver.js and its styles load on the tap, not with the app: most
      // farmers never take the tour, and it was 8 KB gzip of every first load.
      // driver.css before tour.css, so the app's look wins the cascade.
      let driver: typeof import('driver.js').driver
      try {
        ;({ driver } = await import('driver.js'))
        await import('driver.js/dist/driver.css')
        await import('./tour.css')
      } catch {
        stop()   // no signal and never fetched: the tour simply does not open
        return
      }
      tour.current?.destroy()

      // Keep the spotlight on its target. driver.js measures it again when the
      // page scrolls or the window changes size, and at no other time — but
      // the page moves under a step without either: the weather arrives and
      // pushes the cards under it down, the field's photo loads, a font swaps
      // in. So the page's own size is watched, and the target's.
      // And a target can stop being the drawn one while its step is up: turn
      // a tablet and the phone's copy gives way to the wide one. Then the
      // step is found again rather than left pointing at the copy that went.
      const settle = () => {
        const d = tour.current
        if (!d?.isActive()) return
        const i = d.getActiveIndex(), el = d.getActiveElement()
        if (i != null && TOUR_STEPS[i]?.target && el && !el.getClientRects().length) d.drive(i)
        else d.refresh()
      }
      const watch = new ResizeObserver(settle)
      watch.observe(document.body)
      window.addEventListener('resize', settle)

      tour.current = driver({
        steps,
        showProgress: true,
        progressText: t('tourProgress').replace('{n}', '{{current}}').replace('{total}', '{{total}}'),
        nextBtnText: `${t('tourNext')} →`,
        prevBtnText: `← ${t('tourBack')}`,
        doneBtnText: t('tourDone'),
        popoverClass: 'ar-tour',
        overlayColor: '#1b140d',
        overlayOpacity: 0.62,
        stagePadding: 6,
        stageRadius: 18,
        // The page jumps to a step's card rather than gliding to it. A glide
        // is the browser's to run, in its own time: on a busy or throttled
        // screen it started seconds late, and until it did the spotlight sat
        // on a card that was still off the screen. The spotlight itself still
        // travels from the last card to this one, so the move is not abrupt.
        smoothScroll: false,
        allowClose: true,
        onPopoverRender: (pop, { index }) => controls(pop, index ?? 0),
        // A tall panel goes to the top of the screen, not its middle. Centred,
        // the weather on a phone leaves less room beneath it than the tour's
        // own card needs, and the card then sat on the thing it was describing.
        // (Where the page cannot scroll that far, driver.js centres it as before.)
        onHighlightStarted: (el) => {
          const r = el?.getBoundingClientRect()
          if (r && r.height > window.innerHeight * 0.4) window.scrollBy(0, r.top - 16)
        },
        onHighlighted: (el, _step, { index }) => { if (el) watch.observe(el); speak(index ?? 0) },
        onDeselected: (el) => { if (el) watch.unobserve(el); stop() },
        onDestroyed: () => { watch.disconnect(); window.removeEventListener('resize', settle); stop() },
        // Spray check and Alerts open their own screens when tapped, and the
        // steps before them are about Home. Back from there used to wait five
        // seconds on each card that was no longer on screen and skip it, all
        // the way to the welcome; now it goes back to Home first.
        onPrevClick: () => {
          const d = tour.current
          const before = TOUR_STEPS[(d?.getActiveIndex() ?? 0) - 1]
          if (before?.target && !drawn(before.target) && where.current !== '/app' && where.current !== '/app/') navigate('/app')
          d?.movePrevious()
        },
      })
      tour.current.drive()
    }
    // The tour explains Home first: open it, then start once it has drawn.
    if (where.current !== '/app' && where.current !== '/app/') {
      navigate('/app')
      window.setTimeout(() => void run(), 350)
    } else void run()
  }, [lang, navigate, seenKey, speak, t])

  useEffect(() => () => { tour.current?.destroy(); audio.current?.pause() }, [])

  const later = () => {
    store.set(seenKey, '1')
    setAnsweredFor(seenKey)
  }

  return (
    <Ctx.Provider value={{ start }}>
      {children}
      {asking && !onCall && (
        <div className="fixed inset-0 z-[60] flex items-end sm:items-center justify-center bg-soil-dark/55 p-4 animate-fadein"
          role="dialog" aria-modal="true" aria-labelledby="tour-ask-title">
          <section className="relative w-full max-w-md rounded-3xl bg-leaf-deep text-cream p-6 overflow-hidden shadow-2xl">
            <span aria-hidden className="absolute -right-10 -top-12 w-44 h-44 rounded-full bg-ochre/25 blur-2xl" />
            <span className="relative w-14 h-14 rounded-2xl bg-cream/10 ring-1 ring-ochre/50 flex items-center justify-center">
              <Headphones className="w-7 h-7 text-ochre" />
            </span>
            <h2 id="tour-ask-title" className="relative mt-4 text-xl font-semibold leading-snug">{t('tourInviteTitle')}</h2>
            <p className="relative mt-1.5 text-[15px] text-cream/75 leading-snug">{t('tourInviteBody')}</p>
            {/* Side by side when both labels fit, one above the other when a language needs the width. */}
            <div className="relative mt-6 flex flex-wrap gap-2">
              <button onClick={start} autoFocus
                className="flex-auto min-h-[50px] px-5 rounded-full bg-ochre text-soil-dark text-[15px] font-semibold hover:brightness-105">
                {t('tourStart')}
              </button>
              <button onClick={later} className="flex-auto min-h-[50px] px-5 rounded-full border border-cream/25 text-[15px] font-medium hover:bg-cream/10">
                {t('tourLater')}
              </button>
            </div>
          </section>
        </div>
      )}
    </Ctx.Provider>
  )
}

/** The way back into the tour, any time: the sidebar on a wide screen
 *  (`variant="sidebar"`), the foot of Home on a phone (`variant="row"`). */
export function TourButton({ variant }: { variant: 'sidebar' | 'row' }) {
  const { t } = useFarmer()
  const { start } = useTour()
  if (variant === 'sidebar') {
    return (
      <button onClick={start}
        className="relative hidden lg:flex mx-4 mt-auto mb-2 items-center gap-2.5 rounded-xl bg-ochre/15 border border-ochre/30 px-3 py-2.5 text-left text-[13px] font-medium text-cream hover:bg-ochre/25">
        <Headphones className="w-4 h-4 shrink-0 text-ochre" />
        <span className="flex-1">{t('tourMenu')}</span>
      </button>
    )
  }
  return (
    <button onClick={start}
      className="lg:hidden w-full mb-16 flex items-center gap-3 rounded-2xl bg-white border border-soil-dark/10 p-3 text-left hover:border-leaf/40">
      <span className="shrink-0 w-10 h-10 rounded-xl bg-leaf-deep/10 flex items-center justify-center">
        <Headphones className="w-5 h-5 text-leaf-deep" />
      </span>
      <span className="flex-1 min-w-0">
        <span className="block text-sm font-semibold">{t('tourMenu')}</span>
        <span className="block text-[13px] text-soil-dark/75">{t('tourInviteBody')}</span>
      </span>
      <span className="text-leaf-deep">→</span>
    </button>
  )
}
