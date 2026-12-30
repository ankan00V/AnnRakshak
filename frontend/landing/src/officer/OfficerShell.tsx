// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useRef, useState } from 'react'
import { BrainCircuit, ClipboardList, Loader2, Map as MapIcon, Megaphone, Package, RefreshCw, Sunrise, Users, X } from 'lucide-react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import ErrorBoundary from '../ui/ErrorBoundary'
import { api, ApiError } from '../api/client'
import type { SweepJob } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import AccountMenu, { type PrivacyLabels } from '../auth/AccountMenu'
import { useAsync } from '../lib/hooks'
import { DemoDataTag } from './panels'
import Darpan from './Darpan'
import { OfficerLangPicker, OfficerLangProvider, useOT, type OT } from './lang'
import { Toasts } from '../ui/Toast'
import BrandMark from '../ui/BrandMark'

/** The district office, laid out as a desk rather than as a brochure.
 *
 *  The same family as the farmer app — the green frame, white cards, the serif
 *  page titles — so the two read as one product. What differs is density: this
 *  is hundreds of farms, a queue and a staff roster on a laptop, so the frame
 *  carries the counts, and each page opens on what needs a person.
 */
const TABS: { to: string; end?: boolean; icon: typeof Sunrise; label: string;
  count?: 'queue' | 'gaps' | 'officers'; supervisorOnly?: boolean }[] = [
  { to: '/officer', end: true, icon: Sunrise, label: 'offToday' },
  { to: '/officer/queue', icon: ClipboardList, label: 'offQueue', count: 'queue' },
  { to: '/officer/map', icon: MapIcon, label: 'offMap' },
  { to: '/officer/advisories', icon: Megaphone, label: 'offAdvisories' },
  { to: '/officer/inputs', icon: Package, label: 'offInputs' },
  { to: '/officer/model', icon: BrainCircuit, label: 'offModelGaps', count: 'gaps' },
  // Staffing — colleagues' names, their loads, who is waiting to be let in —
  // is the office's business and not every officer's.
  { to: '/officer/officers', icon: Users, label: 'offOfficers', count: 'officers', supervisorOnly: true },
]

const SWEEP_POLL_MS = 1500
/** Readings missed in a row before the sweep is given up on (a minute or so of no signal). */
const SWEEP_MISSES = 40

/** The officer's own data, and erasing it. Erasing removes the person — name,
 *  email, phone, office details, sessions, browsers — and keeps the record of
 *  official acts (verdicts, advisories, the office audit trail), which a
 *  district must be able to answer for; a case still waiting on this desk goes
 *  back to the district queue (backend/app/erasure.py:close_officer). */
const officerPrivacy = (t: OT): PrivacyLabels => ({
  yourData: t('yourData'), downloadData: t('downloadData'),
  deleteAccount: t('deleteAccount'), deleteWhat: t('offPrivacyDelete'),
  typeToConfirm: t('deleteTypeToConfirm'), confirmWord: t('deleteConfirmWord'),
  forever: t('deleteForever'), cancel: t('deleteCancel'), done: t('deleteDone'),
  offline: t('offline'), failed: t('notSaved'),
  what: t('privacyWhat'), phone: t('offPrivacyContact'), cookie: t('offPrivacyCookie'),
  noAds: t('privacyNoAds'), server: t('offPrivacyServer'), others: t('offPrivacyOthers'),
})

export default function OfficerShell() {
  return (
    <OfficerLangProvider>
      <Desk />
    </OfficerLangProvider>
  )
}

/** The district sweep runs on the server and is watched from here: the
 *  request used to hold every farm's weather call, time out on a real
 *  district, and leave the button spinning with nothing said. */
function useSweep(onFinished: () => void) {
  const [job, setJob] = useState<SweepJob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<number | null>(null)
  const finished = useRef(onFinished)
  useEffect(() => { finished.current = onFinished })
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current) }, [])

  const watch = (id: string, missed = 0) => {
    timer.current = window.setTimeout(async () => {
      try {
        const next = await api.sweepProgress(id)
        setJob(next)
        if (next.status === 'running') watch(id)
        else finished.current()
      } catch (e) {
        // A missed reading is not the end of the sweep: look again, a few
        // times. A sweep the server no longer knows ended with its restart.
        if (missed < SWEEP_MISSES && !(e instanceof ApiError && e.status === 404)) return watch(id, missed + 1)
        setJob(null)
        setError((e as Error).message)
      }
    }, SWEEP_POLL_MS)
  }

  const start = async () => {
    setError(null)
    try {
      const j = await api.runAll()
      setJob(j)
      if (j.status === 'running') watch(j.id)
      else finished.current()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return { job, error, start, clear: () => { setJob(null); setError(null) } }
}

function Desk() {
  const { me } = useAuth()
  const { t, lang } = useOT()
  const { key, pathname } = useLocation()
  // Cached under a name the screens share, so the rail costs nothing on top
  // of the page you opened. The queue badge counts the officer's own queue,
  // as the queue does — it counted every open case in the state.
  const work = useAsync(() => api.worklist(lang), [lang], 'worklist')
  const caseCounts = useAsync(() => api.caseCounts(), [key], 'caseCounts')
  // The same cached summary the Today page reads: it says whether this
  // console is looking at the demo line.
  const summary = useAsync(() => api.summary(lang), [lang], 'summary')
  const states = me?.profile?.states ?? []

  const boss = me?.profile?.supervisor === true
  // The demo officer's console reads the demo line, whose verdicts and
  // inspections are made up (panels.DemoDataTag). Said in the frame, on every
  // page, not only beside the one number somebody thought to label.
  const demoData = summary.data?.includes_demo_data === true || me?.is_demo === true
  const tabs = TABS.filter((tab) => !tab.supervisorOnly || boss)

  const counts: Record<string, number | null> = {
    queue: caseCounts.data?.open ?? null,
    gaps: work.data?.unnamed_problems ?? null,
    officers: work.data?.pending_officers ?? null,
  }

  const sweep = useSweep(() => { work.reload(); caseCounts.reload() })
  const job = sweep.job
  const sweeping = job?.status === 'running'
  const sources = job ? Object.entries(job.weather_sources).map(([k, v]) => `${v} ${k}`).join(', ') : ''
  const sweepLine = sweep.error ? t('offSweepCouldNotStart', { error: sweep.error })
    : !job ? null
      : job.status === 'running' ? t('offSweepRunning', { done: job.done, farms: job.farms, alerts: job.alerts_issued })
        : job.status === 'failed' ? t('offSweepFailed')
          : [t('offSweepDone', { alerts: job.alerts_issued, farms: job.farms }),
            sources && t('offSweepWeather', { sources }),
            job.failed ? (job.failed === 1 ? t('offSweepSkippedOne') : t('offSweepSkipped', { n: job.failed })) : '',
          ].filter(Boolean).join(' ')
  const sweepBad = !!sweep.error || job?.status === 'failed'

  return (
    <Toasts undoLabel={t('offUndo')} dismissLabel={t('offDismiss')}>
    <div lang={lang} className="min-h-screen bg-[#1d4a2c] text-soil-dark">
      <header className="fixed inset-x-0 top-0 z-30 bg-[#1d4a2c] text-white">
        <div className="flex h-16 items-center justify-between gap-2 px-3 sm:gap-3 sm:px-4 lg:px-5">
          <div className="flex min-w-0 items-center gap-2 sm:gap-3">
            {/* The mark is the only thing inside, so without a name this link
                reaches a screen reader as "link" and nothing else. */}
            <Link to="/" aria-label="AnnRakshak" className="shrink-0"><BrandMark size={38} /></Link>
            <span className={demoData ? 'hidden min-w-0 sm:block' : 'min-w-0'}>
              <span className="block truncate text-[16px] font-semibold leading-tight tracking-tight sm:text-[18px]">AnnRakshak</span>
              <span className="block truncate text-[12px] text-white/70">
                {t('offDistrictOffice')}{states.length ? ` · ${states.join(' · ')}` : ''}
              </span>
            </span>
            {demoData && <DemoDataTag tone="dark" />}
          </div>
          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2.5">
            <OfficerLangPicker />
            {/* A sweep writes alerts on every field it scores; the shared demo
                officer writes on none (backend auth.refuse_demo). */}
            {boss && !me?.is_demo && <button onClick={() => void sweep.start()} disabled={sweeping} title={t('offRunSweepTitle')}
              className="flex min-h-[40px] items-center gap-2 rounded-full bg-[#d29a3a] px-4 text-[14px] font-semibold text-white shadow-[0_6px_16px_-8px_rgba(0,0,0,0.5)] transition hover:brightness-110 disabled:opacity-60">
              {sweeping ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
              <span className="hidden sm:inline">{t('offRunSweep')}</span>
            </button>}
            <AccountMenu logoutLabel={t('authLogout')} demoLabel={t('offDemoData')} profile={{ to: '/officer/profile', label: t('offMyRecord') }}
              privacy={officerPrivacy(t)} />
          </div>
        </div>

        {/* Phone and tablet: the rail lies down under the header. */}
        <nav className="no-scrollbar flex gap-1.5 overflow-x-auto px-3 pb-2.5 lg:hidden">
          {tabs.map(({ to, end, icon: Icon, label, count }) => (
            <NavLink key={to} to={to} end={end}
              className={({ isActive }) => `flex min-h-[38px] items-center gap-2 whitespace-nowrap rounded-full px-3.5 text-[14px] transition-colors ${
                isActive ? 'bg-[#d29a3a] font-semibold text-white' : 'text-white/80 hover:bg-white/10'}`}>
              {({ isActive }) => (
                <>
                  <Icon className="h-4 w-4" />
                  {t(label)}
                  {count && counts[count] ? <Badge n={counts[count]!} on={isActive} /> : null}
                </>
              )}
            </NavLink>
          ))}
        </nav>
      </header>

      <nav className="fixed bottom-0 left-0 top-16 hidden w-60 flex-col gap-1 px-3 pt-4 lg:flex">
        {tabs.map(({ to, end, icon: Icon, label, count }) => (
          <NavLink key={to} to={to} end={end}
            className={({ isActive }) => `flex min-h-[48px] items-center gap-3 rounded-2xl px-3.5 text-[15px] transition-colors ${
              isActive ? 'bg-[#d29a3a] font-semibold text-white shadow-[0_8px_18px_-10px_rgba(0,0,0,0.55)]' : 'text-white/80 hover:bg-white/[0.07] hover:text-white'}`}>
            {({ isActive }) => (
              <>
                <Icon className="h-5 w-5 shrink-0" strokeWidth={isActive ? 2.2 : 1.8} />
                <span className="flex-1">{t(label)}</span>
                {count && counts[count] ? <Badge n={counts[count]!} on={isActive} /> : null}
              </>
            )}
          </NavLink>
        ))}
        <p className="mb-5 mt-auto px-3.5 text-[12px] leading-relaxed text-white/55">
          {t(demoData ? 'offRailDemoNote' : 'offRailNote')}
        </p>
      </nav>

      {/* The working sheet: cream, its corner turned in against the green frame. */}
      <main className="pt-[7.25rem] lg:pl-60 lg:pt-16">
        <div className="relative min-h-[calc(100vh-4rem)] overflow-hidden bg-[#f4f1e8] lg:rounded-tl-[32px]">
          <img aria-hidden src="/photos/hills.webp" alt=""
            className="pointer-events-none absolute inset-x-0 top-0 h-56 w-full object-cover opacity-30 [mask-image:linear-gradient(to_bottom,black,transparent)]" />
          <div className="relative mx-auto max-w-[1240px] space-y-6 px-4 py-6 lg:px-10 lg:py-8">
            {sweepLine && (
              <div role="status" className={`flex items-start gap-3 rounded-2xl px-4 py-3 text-[14px] ${
                sweepBad ? 'bg-[#fdf0ed] text-[#9a2f17]' : 'bg-[#e3efd9] text-leaf-deep'}`}>
                {sweeping && <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin" aria-hidden />}
                <span className="flex-1">{sweepLine}</span>
                {!sweeping && (
                  <button onClick={sweep.clear} aria-label={t('offDismiss')} className="shrink-0 opacity-70 hover:opacity-100">
                    <X className="h-4 w-4" />
                  </button>
                )}
                {sweeping && job && job.farms > 0 && (
                  <span className="tabular-nums">{Math.round((job.done / job.farms) * 100)}%</span>
                )}
              </div>
            )}
            <div key={key} className="animate-fadein space-y-6">
              <ErrorBoundary inline home="/officer" resetKey={pathname}>
                <Outlet />
              </ErrorBoundary>
            </div>
          </div>
        </div>
      </main>

      {/* The officers' own assistant. Krishi belongs to the farmers. */}
      <Darpan />
    </div>
    </Toasts>
  )
}

function Badge({ n, on }: { n: number; on: boolean }) {
  return (
    <span className={`flex h-[22px] min-w-[22px] shrink-0 items-center justify-center rounded-full px-1.5 text-[12px] font-semibold tabular-nums ${
      on ? 'bg-white text-[#8a5a17]' : 'bg-[#d29a3a] text-white'}`}>
      {n > 99 ? '99+' : n}
    </span>
  )
}
