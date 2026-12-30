// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle, ArrowRight, ArrowUpDown, Bell, BookmarkPlus, CheckCircle2, CheckSquare, Clock, Filter, FlaskConical, Hourglass, Inbox, Keyboard, Loader2, MessageSquareText, Minus, PenLine, Search, Square, Timer, TrendingDown, Users, X,
} from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import type { CaseBrief, CaseListItem, CaseQuery } from '../../api/types'
import { useAsync, useNow } from '../../lib/hooks'
import { Card, ErrorBox } from '../../ui/kit'
import { useToast } from '../../ui/Toast'
import { PageHead } from '../panels'
import { useOT, type OT } from '../lang'
import { useAuth } from '../../auth/AuthContext'
import { CaseView, QueueSkeleton, reasonText, RespondBy } from '../../expert/ExpertConsole'
import DemoOfficerNotice from '../DemoOfficerNotice'

const VIEWS_KEY = 'ar.officer.views'
const POLL_MS = 30000

type SavedView = { name: string; query: string }

function savedViews(): SavedView[] {
  try {
    return JSON.parse(localStorage.getItem(VIEWS_KEY) || '[]') as SavedView[]
  } catch {
    return []
  }
}

const CROPS = ['rice', 'maize', 'cotton', 'soybean']

const OPEN_SCOPES = [['all', 'offScopeAll'], ['mine', 'offScopeMine'], ['unassigned', 'offScopeUnassigned']] as const
const ANSWER_SCOPES = [['mine', 'offMyAnswers'], ['all', 'offWholeOffice']] as const

/** The most answers the server lists at once (routers/expert.list_cases). A
 *  full page is the newest of them, not how many there are. */
const ANSWERS_LISTED = 300

/** The queue, inside the console rather than in a separate app.
 *
 *  An officer narrows it the way they actually would — my desk, this district,
 *  this crop, only what is overdue — and moves a morning's triage in one press
 *  instead of opening twenty cases to hand each one on. Every filter lives in
 *  the URL, so the tiles on Today and the district table link straight into a
 *  filtered queue. */
export default function Queue() {
  const [params, setParams] = useSearchParams()
  // A notification about one case, or a link from a farm's page, names the
  // case to open (?case=12): it used to search the queue by the farmer's name
  // and leave the officer to find it.
  const [selected, setSelected] = useState<number | null>(() => {
    const id = Number(params.get('case'))
    return Number.isInteger(id) && id > 0 ? id : null
  })
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [views, setViews] = useState<SavedView[]>(savedViews)
  const [fresh, setFresh] = useState(0)
  const [showKeys, setShowKeys] = useState(false)
  const { say, complain } = useToast()
  const { me } = useAuth()
  const { t, tn, lang } = useOT()
  // Moving somebody else's cases is a supervisor's call, so an ordinary desk
  // gets "take it" rather than a bulk control the server declines. Taking a
  // case onto your own desk is everybody's.
  const cursor = useRef(0)

  const query: CaseQuery = useMemo(() => ({
    status: (params.get('status') as CaseQuery['status']) ?? 'open',
    scope: (params.get('scope') as CaseQuery['scope']) ?? 'all',
    district: params.get('district') ?? undefined,
    crop: params.get('crop') ?? undefined,
    target: params.get('target') ?? undefined,
    overdue: params.get('overdue') === '1',
    // Without this the "Set aside" button wrote a URL parameter nobody read,
    // so a snoozed case could be hidden and never looked at again.
    snoozed: params.get('snoozed') === '1',
    q_text: params.get('q') ?? undefined,
    sort: (params.get('sort') as CaseQuery['sort']) ?? 'oldest',
    lang,
  }), [params, lang])

  // Two lists on one page: what is waiting for an answer, and the answers this
  // officer has given. "All" (either status) is kept for a link to one case.
  const answered = query.status === 'resolved'
  const key = JSON.stringify(query)
  // The rows say which list they are, because the last ones stay up while the
  // next are fetched: open cases were not to be drawn, or counted, as answers.
  const list = useAsync(async () => ({ answered, rows: await api.cases(query) }), [key])
  // The same count the rail's badge shows, and the promise the overdue
  // filter measures against, both from the server.
  const counts = useAsync(() => api.caseCounts(), [key], 'caseCounts')
  const slaHours = counts.data?.sla_hours ?? 24
  // Only a supervisor may place a case by name, so only a supervisor asks
  // who is on the books.
  const mayMoveOthers = me?.profile?.supervisor === true
  // The shared demo officer walks the queue and moves nothing in it.
  const demo = me?.is_demo === true
  const officers = useAsync(
    () => (mayMoveOthers ? api.officers(query.district) : Promise.resolve([])),
    [query.district, mayMoveOthers])

  const set = (k: string, v: string | null) => {
    const next = new URLSearchParams(params)
    if (v === null || v === '') next.delete(k)
    else next.set(k, v)
    setParams(next, { replace: true })
    setPicked(new Set())
  }

  // A new [] every render restarts the poll timer and re-binds the keys below.
  const listed = list.data?.answered === answered ? list.data.rows : null
  const rows = useMemo(() => listed ?? [], [listed])
  const capped = answered && rows.length >= ANSWERS_LISTED
  const districts = useMemo(
    () => [...new Set(rows.map((c) => c.district))].sort(), [rows])

  const toggle = (id: number) => setPicked((s) => {
    const next = new Set(s)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  })

  const move = async (toUserId: number | null) => {
    const ids = [...picked]
    const before = new Map(rows.filter((c) => picked.has(c.id)).map((c) => [c.id, c.assigned_to]))
    setBusy(true)
    try {
      const r = await api.bulkAssign(ids, toUserId)
      setPicked(new Set())
      list.reload()
      say(r.skipped ? t('offMoved', { moved: r.moved, skipped: r.skipped }) : t('offMovedAll', { moved: r.moved }),
        async () => {
          // Put each one back where it was, one call per previous holder.
          const groups = new Map<number | null, number[]>()
          for (const [id, holder] of before) groups.set(holder, [...(groups.get(holder) ?? []), id])
          for (const [holder, list_] of groups) await api.bulkAssign(list_, holder)
          list.reload()
        })
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const snooze = useCallback(async (id: number) => {
    try {
      await api.snoozeCase(id, 24)
      list.reload()
      say(t('offSetAsideToast'), async () => { await api.wakeCase(id); list.reload() })
    } catch (e) {
      complain((e as Error).message)
    }
  }, [list, say, complain, t])

  // Taking a case is every officer's to do, and has its own call: it went
  // through "reassign by name", which only a supervisor may use, so the
  // button the queue offered an ordinary desk was refused every time.
  const takeIt = useCallback(async (id: number) => {
    try {
      await api.takeCase(id)
      list.reload()
      counts.reload()
      say(t('offOnYourDesk'))
    } catch (e) {
      complain((e as Error).message)
    }
  }, [list, counts, say, complain, t])

  // A case handed on is no longer this desk's to read, so there is nothing
  // left to show in the pane: close it and say where the case went. It used to
  // ask the server for the case again, which answered "case not found" to the
  // officer who had just passed it to the right person.
  const handedOff = useCallback((to: CaseBrief) => {
    list.reload()
    if (to.assigned_to !== null && to.assigned_to === me?.id) {
      // One officer covers this district, so the router had nowhere to send it
      // and gave it back. Saying "handed on" there would be a lie.
      say(t('offStillYours', { id: to.id }))
      return
    }
    setSelected(null)
    say(to.assigned_name
      ? t('offNowWith', { id: to.id, name: to.assigned_name })
      : t('offBackInQueue', { id: to.id }))
  }, [list, me, say, t])

  const activeFilters = ['district', 'crop', 'target', 'overdue', 'snoozed', 'q'].filter((k) => params.get(k))

  /** Switch between the two lists. The filters that only mean something for
   *  open cases (overdue, set aside, sort) do not follow into the answers. */
  const showList = (which: 'open' | 'resolved') => {
    const next = new URLSearchParams(params)
    for (const k of ['status', 'scope', 'overdue', 'snoozed', 'sort', 'case']) next.delete(k)
    if (which === 'resolved') { next.set('status', 'resolved'); next.set('scope', 'mine') }
    setParams(next, { replace: true })
    setPicked(new Set())
    setSelected(null)
    setFresh(0)
  }

  /** Every filter off, on the list that is open: clearing one on the answers
   *  is not a wish to leave them. */
  const clearFilters = () => {
    setParams(new URLSearchParams(answered ? { status: 'resolved', scope: query.scope ?? 'mine' } : {}), { replace: true })
    setPicked(new Set())
  }
  // At a glance: how many answers, and how often the model had it right.
  const confirmed = rows.filter((c) => c.verdict?.verdict === 'confirmed').length
  const corrected = rows.filter((c) => c.verdict?.verdict === 'corrected').length

  // A queue that never changes while you watch it looks broken. Ask quietly,
  // only while the tab is in front of somebody.
  //
  // The newest case is the highest id, whichever way the list is sorted: it
  // was the last row, which under "newest first" is the oldest, so the banner
  // announced every case on the screen as new.
  const newest = rows.reduce((m, c) => Math.max(m, c.id), 0)
  useEffect(() => {
    // Only for the list as it stands: the waiting cases, under the filters on
    // screen. An empty list still says when the first case comes.
    if (!listed || query.status !== 'open' || query.snoozed) return
    const tick = async () => {
      if (document.hidden) return
      try {
        const { new_cases } = await api.newCasesSince(newest, query)
        setFresh(new_cases)
      } catch { /* a queue that cannot count is still a queue */ }
    }
    const id = setInterval(tick, POLL_MS)
    return () => clearInterval(id)
  }, [newest, query, listed])

  // Triage is a keyboard job: j and k walk the list, a takes the case, s sets
  // it aside, x picks it for a bulk move, and ? says so.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      const at = Math.max(0, rows.findIndex((c) => c.id === selected))
      const go = (i: number) => {
        const next = rows[Math.min(Math.max(i, 0), rows.length - 1)]
        if (next) {
          setSelected(next.id)
          cursor.current = rows.indexOf(next)
        }
      }
      if (e.key === 'j') { e.preventDefault(); go(selected == null ? 0 : at + 1) }
      else if (e.key === 'k') { e.preventDefault(); go(selected == null ? 0 : at - 1) }
      else if (e.key === '?') { e.preventDefault(); setShowKeys((v) => !v) }
      else if (e.key === 'Escape') setSelected(null)
      else if (answered) { /* an answered case is not taken, set aside or moved */ }
      else if (selected != null && !demo && e.key === 'a') { e.preventDefault(); void takeIt(selected) }
      else if (selected != null && !demo && e.key === 's') { e.preventDefault(); void snooze(selected) }
      else if (selected != null && e.key === 'x') { e.preventDefault(); toggle(selected) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [rows, selected, demo, answered, takeIt, snooze])

  const saveView = () => {
    const name = window.prompt(t('offNameView'), params.toString() ? t('offNameViewDefault') : t('offEverything'))
    if (!name) return
    const next = [...views.filter((v) => v.name !== name), { name, query: params.toString() }]
    setViews(next)
    try {
      localStorage.setItem(VIEWS_KEY, JSON.stringify(next))
    } catch { /* private mode: the view lasts this session */ }
    say(t('offSavedView', { name }))
  }

  const split = selected !== null

  const field = 'min-h-[44px] w-full rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'
  const chip = (on: boolean, tone = 'leaf') => `flex min-h-[44px] items-center justify-center gap-1.5 rounded-2xl px-4 text-[14px] font-medium ring-1 transition-colors ${
    on ? (tone === 'ember' ? 'bg-[#fdf0ed] text-[#b5381c] ring-[#b5381c]/30' : 'bg-[#e3efd9] text-leaf-deep ring-[#4b8b3b]/40') : 'bg-white text-soil-dark/80 ring-soil-dark/10 hover:bg-[#f8f6f0]'}`

  return (
    <>
      <PageHead title={t('offQueue')} purpose={t('offQueuePurpose')}>
        <button onClick={() => setShowKeys((v) => !v)}
          className="flex min-h-[40px] items-center gap-2 rounded-full bg-white px-4 text-[13px] font-medium text-soil-dark/80 shadow-sm ring-1 ring-soil-dark/10 hover:bg-[#f8f6f0]">
          <Keyboard className="h-4 w-4" aria-hidden /> {t('offShortcuts')}
        </button>
      </PageHead>
    <div className={`grid items-start gap-5 ${split ? 'lg:grid-cols-[minmax(340px,420px)_1fr]' : ''}`}>
      {/* With a case open, the list stays in view and scrolls on its own, so a
          long case does not leave an empty column beside it. */}
      <div className={`min-w-0 space-y-4 ${split ? 'no-scrollbar lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto lg:pb-4' : ''}`}>
        <Card className="space-y-3 p-4 lg:p-5">
          {/* The two lists, first thing on the page: the cases waiting for an
              answer, and the ones this officer has answered. */}
          <div role="tablist" aria-label={t('offWhichCases')} className="grid grid-cols-2 gap-2">
            {([['open', t('offToAnswer'), Inbox],
              ['resolved', t(answered && query.scope !== 'mine' && mayMoveOthers ? 'offResolved' : 'offResolvedByMe'), CheckCircle2],
            ] as const).map(([k, label, Icon]) => {
              const on = k === 'resolved' ? answered : !answered
              return (
                <button key={k} id={`cases-${k}`} role="tab" aria-selected={on} aria-controls="cases-list"
                  onClick={() => { if (!on) showList(k) }}
                  className={`flex min-h-[48px] items-center justify-center gap-1.5 rounded-2xl px-1.5 text-[14px] font-semibold leading-tight ring-1 sm:gap-2 sm:px-2 sm:text-[15px] transition-colors ${
                    on ? 'bg-[#1d4a2c] text-white ring-[#1d4a2c]' : 'bg-white text-soil-dark/75 ring-soil-dark/10 hover:bg-[#f8f6f0]'}`}>
                  <Icon className="hidden h-4 w-4 shrink-0 sm:block" aria-hidden />{label}
                  {on && listed && <span className="shrink-0 rounded-full bg-white/15 px-2 text-[13px] tabular-nums">{rows.length}{capped ? '+' : ''}</span>}
                </button>
              )
            })}
          </div>

          {/* The server lists an ordinary officer's own desk and the unplaced
              cases whatever scope is asked for, so the scopes did nothing for
              them; they are a supervisor's control. A supervisor may read the
              whole office's answers too. */}
          {mayMoveOthers ? (
            <div className="flex gap-1 rounded-[24px] bg-[#f1ede2] p-1">
              {(answered ? ANSWER_SCOPES : OPEN_SCOPES).map(([k, label]) => (
                <button key={k} onClick={() => set('scope', k)} aria-pressed={query.scope === k}
                  className={`min-h-[40px] flex-auto rounded-[20px] px-2 py-1 text-[13px] sm:text-[14px] font-semibold leading-tight transition-colors ${
                    query.scope !== k ? 'text-soil-dark/70 hover:text-soil-dark'
                      : answered ? 'bg-white text-soil-dark shadow-sm' : 'bg-[#1d4a2c] text-white shadow-sm'}`}>
                  {t(label)}
                </button>
              ))}
            </div>
          ) : !answered && (
            <p className="text-[14px] text-soil-dark/75">{t('offScopeOfficer')}</p>
          )}

          <div className="relative">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-soil-dark/70" aria-hidden />
            <input value={params.get('q') ?? ''} onChange={(e) => set('q', e.target.value)}
              placeholder={t('offSearchCases')} aria-label={t('offSearchCases')}
              className={`${field} pl-10`} />
          </div>

          <div className={`grid gap-2 ${split || answered ? 'grid-cols-2' : 'grid-cols-2 md:grid-cols-[1fr_1fr_auto_auto_auto]'}`}>
            <select value={params.get('district') ?? ''} onChange={(e) => set('district', e.target.value)} aria-label={t('offDistrict')} className={field}>
              <option value="">{t('offEveryDistrict')}</option>
              {districts.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
            <select value={params.get('crop') ?? ''} onChange={(e) => set('crop', e.target.value)} aria-label={t('offCrop')} className={field}>
              <option value="">{t('offEveryCrop')}</option>
              {CROPS.map((c) => <option key={c} value={c}>{t(`crop_${c}`)}</option>)}
            </select>
            {!answered && (
              <>
                <button onClick={() => set('overdue', query.overdue ? null : '1')} className={chip(!!query.overdue, 'ember')}>
                  <Timer className="h-4 w-4" aria-hidden /> {t('offPastHours', { n: slaHours })}
                </button>
                <button onClick={() => set('sort', query.sort === 'newest' ? null : 'newest')} className={chip(query.sort === 'newest')}>
                  <ArrowUpDown className="h-4 w-4" aria-hidden /> {query.sort === 'newest' ? t('offNewest') : t('offOldest')}
                </button>
                {/* A case whose sample is out with a plant clinic is in neither
                    tab: it is waiting, and somebody has to be able to find it
                    when the report arrives. "All" is where a link to one case
                    lands, whatever has become of it. */}
                <select value={params.get('status') ?? 'open'} onChange={(e) => set('status', e.target.value)} aria-label={t('offStatus')} className={field}>
                  <option value="open">{t('offOpen')}</option>
                  <option value="pending_lab">{t('offWithLab')}</option>
                  <option value="all">{t('offAll')}</option>
                </select>
              </>
            )}
          </div>

          {(activeFilters.length > 0 || views.length > 0) && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {activeFilters.length > 0 && (
                <button onClick={clearFilters}
                  className="flex min-h-[34px] items-center gap-1 rounded-full bg-soil-dark/5 px-3 text-[13px] text-soil-dark/80 hover:bg-soil-dark/10">
                  <X className="h-3.5 w-3.5" /> {tn('offClearFilters', activeFilters.length)}
                </button>
              )}
              {views.map((v) => (
                <button key={v.name} onClick={() => { setParams(new URLSearchParams(v.query), { replace: true }) }}
                  className="min-h-[34px] rounded-full bg-white px-3 text-[13px] ring-1 ring-soil-dark/15 hover:ring-[#4b8b3b]/50">
                  {v.name}
                </button>
              ))}
              <button onClick={saveView}
                className="flex min-h-[34px] items-center gap-1 rounded-full px-2 text-[13px] text-soil-dark/70 hover:text-soil-dark">
                <BookmarkPlus className="h-4 w-4" /> {t('offSaveView')}
              </button>
            </div>
          )}
        </Card>

        {!answered && fresh > 0 && (
          <button onClick={() => { setFresh(0); list.reload() }}
            className="flex min-h-[44px] w-full items-center justify-center gap-2 rounded-full bg-[#2f6a39] text-[14px] font-semibold text-white">
            <Bell className="h-4 w-4" /> {tn('offNewCases', fresh)}
          </button>
        )}

        {!answered && picked.size > 0 && (
          <Card className="bg-[#eef6ea] p-4">
            <p className="flex items-center gap-1.5 text-[14px] font-semibold">
              <Users className="h-4 w-4" /> {t('offSelected', { n: picked.size })}
            </p>
            {demo ? <DemoOfficerNotice className="mt-3" /> : mayMoveOthers ? (
              <div className="mt-3 flex flex-wrap gap-2">
                <button onClick={() => move(null)} disabled={busy}
                  className="flex min-h-[38px] items-center gap-1.5 rounded-full bg-[#2f6a39] px-4 text-[13px] font-semibold text-white disabled:opacity-60">
                  {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} {t('offRouteFreest')}
                </button>
                {(officers.data ?? []).slice(0, 3).map((o) => (
                  <button key={o.user_id} onClick={() => move(o.user_id)} disabled={busy}
                    className="min-h-[38px] rounded-full bg-white px-4 text-[13px] ring-1 ring-soil-dark/15 disabled:opacity-60">
                    → {o.name} <span className="text-soil-dark/70">({o.open_cases})</span>
                  </button>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-[13px] text-soil-dark/75">{t('offOnlySupervisorMoves')}</p>
            )}
          </Card>
        )}

        {showKeys && (
          <Card className="space-y-1.5 p-4 text-[13px] text-soil-dark/80">
            <p>{t('offKeysWalk')}</p>
            {!demo && !answered && <p>{t('offKeysTake')}</p>}
            <p>{t(answered ? 'offKeysClose' : 'offKeysPick')}</p>
          </Card>
        )}

        <div id="cases-list" role="tabpanel" aria-labelledby={answered ? 'cases-resolved' : 'cases-open'}>
        <Card className="p-2 sm:p-3">
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 px-2 pb-2 pt-1">
            <span className="flex items-center gap-1.5 text-[14px] font-medium text-soil-dark/80">
              <Filter className="h-4 w-4" aria-hidden />
              {!listed ? t('offLoading') : !answered ? tn('offCases', rows.length)
                : `${capped ? t('offNewestAnswers', { n: rows.length }) : tn('offAnswers', rows.length)}${
                  confirmed + corrected ? ` · ${t('offAnswersSplit', { c: confirmed, x: corrected })}` : ''}`}
            </span>
            {!answered && <span className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <button onClick={() => set('snoozed', params.get('snoozed') ? null : '1')}
                className={`flex items-center gap-1 text-[13px] ${params.get('snoozed') ? 'font-semibold text-[#9a6210]' : 'text-soil-dark/70 hover:text-soil-dark'}`}>
                <Clock className="h-4 w-4" /> {t('offSetAsideFilter')}
              </button>
              {rows.length > 0 && (
                <button onClick={() => setPicked(picked.size === rows.length ? new Set() : new Set(rows.map((c) => c.id)))}
                  className="flex items-center gap-1 text-[13px] text-soil-dark/70 hover:text-soil-dark">
                  {picked.size === rows.length ? <CheckSquare className="h-4 w-4" /> : <Square className="h-4 w-4" />}
                  {t('offSelectAll')}
                </button>
              )}
            </span>}
          </div>

          {list.error && <ErrorBox error={list.error} onRetry={list.reload} retryLabel={t('offTryAgain')} offlineLabel={t('offOffline')} />}
          {list.loading && !listed && <QueueSkeleton />}
          {listed && rows.length === 0 && (
            <p className="m-2 rounded-2xl bg-[#f8f6f0] p-6 text-center text-[14px] text-soil-dark/75">
              {answered
                ? (activeFilters.length > 0 ? `${t('offNoAnswersMatch')} ${t('offTryClearing')}` : t('offNoAnswersYet'))
                : `${t('offNothingMatches')} ${activeFilters.length > 0 ? t('offTryClearing') : t('offQueueClear')}`}
            </p>
          )}

          <ul className="divide-y divide-soil-dark/[0.06]">
            {rows.map((c) => (
              <li key={c.id}>
                {answered
                  ? <AnsweredRow c={c} t={t} compact={split} active={selected === c.id} onOpen={() => setSelected(c.id)} />
                  : <QueueRow c={c} t={t} slaHours={slaHours} compact={split} active={selected === c.id} picked={picked.has(c.id)}
                      onPick={() => toggle(c.id)} onOpen={() => setSelected(c.id)} />}
              </li>
            ))}
          </ul>
        </Card>
        </div>
      </div>

      {split && (
        <div className="min-w-0">
          <CaseView id={selected!} onBack={() => setSelected(null)} onHandedOff={handedOff}
            onTake={() => takeIt(selected!)} onSetAside={() => { void snooze(selected!); setSelected(null) }}
            onResolved={() => { list.reload(); counts.reload() }} />
        </div>
      )}
    </div>
    </>
  )
}

const RISK = {
  high: { cls: 'bg-[#fdf0ed] text-[#b5381c]', label: 'offRiskHigh' },
  medium: { cls: 'bg-[#fdf5e6] text-[#9a6210]', label: 'offRiskMedium' },
  low: { cls: 'bg-[#eef6ea] text-[#2f6a39]', label: 'offRiskLow' },
} as const

/** "54 min ago", "3 h ago", "2 days ago". */
function ago(iso: string | null, now: number, t: OT) {
  if (!iso) return ''
  const m = (now - new Date(iso).getTime()) / 6e4
  if (m < 60) return t('offMinAgo', { n: Math.max(1, Math.round(m)) })
  if (m < 48 * 60) return t('offHoursAgo', { n: Math.round(m / 60) })
  return t('offDaysAgo', { n: Math.round(m / 1440) })
}

const NEWS = {
  got_worse: { icon: TrendingDown, cls: 'bg-[#fdf0ed] text-[#b5381c]' },
  improved: { icon: CheckCircle2, cls: 'bg-[#eef6ea] text-[#2f6a39]' },
  no_change: { icon: Minus, cls: 'bg-[#fdf5e6] text-[#9a6210]' },
  replied: { icon: MessageSquareText, cls: 'bg-sky-50 text-sky-800' },
} as const

/** What the farmer last said about this case, filled in until it is read, and
 *  whether the officer is waiting on them. */
function FarmerMarks({ c, t }: { c: CaseListItem; t: OT }) {
  const n = c.news ? NEWS[c.news] : null
  return (
    <>
      {n && (
        <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[12px] font-semibold ${n.cls} ${c.news_unread ? 'ring-1 ring-current' : ''}`}>
          <n.icon className="h-3.5 w-3.5" aria-hidden /> {t(`offMark_${c.news}`)}
          {c.news_unread && <span className="sr-only">{t('offUnread')}</span>}
        </span>
      )}
      {(c.waiting_on_farmer ?? 0) > 0 && (
        <span className="inline-flex items-center gap-1 rounded-full bg-[#fdf5e6] px-2.5 py-0.5 text-[12px] font-medium text-[#9a6210]">
          <Hourglass className="h-3.5 w-3.5" aria-hidden /> {t('offWaitingFarmer')}
        </span>
      )}
    </>
  )
}

/** One case on the list: the photo, who and where, why it is here, how long it
 *  has waited, and the way into it. */
function QueueRow({ c, t, slaHours, compact, active, picked, onPick, onOpen }: {
  c: CaseListItem; t: OT; slaHours: number; compact: boolean; active: boolean; picked: boolean
  onPick: () => void; onOpen: () => void
}) {
  const risk = RISK[(c.severity as keyof typeof RISK)] ?? RISK.medium
  // Ticks, so a quiet queue still turns a case "late" when its time passes.
  const now = useNow()
  const hours = c.created_at ? (now - new Date(c.created_at).getTime()) / 3.6e6 : 0
  const audit = c.reason === 'AI_AUDIT'
  // An audit of the model's advice is not a farmer waiting: never "late".
  const late = c.status === 'open' && hours > slaHours && !audit
  return (
    <div className={`flex items-center gap-3 rounded-2xl px-2 py-2.5 transition-colors ${active ? 'bg-[#e3efd9]' : 'hover:bg-[#f8f6f0]'}`}>
      <button onClick={onPick} aria-label={t('offSelectCase', { id: c.id })} aria-pressed={picked}
        className="shrink-0 text-soil-dark/70 hover:text-leaf-deep">
        {picked ? <CheckSquare className="h-5 w-5 text-leaf-deep" /> : <Square className="h-5 w-5" />}
      </button>
      <button onClick={onOpen} className="flex min-w-0 flex-1 items-center gap-3 text-left">
        <span className="h-14 w-14 shrink-0 overflow-hidden rounded-xl bg-[#eef3e6]">
          {c.photo && <img src={c.photo} alt="" loading="lazy" className="h-full w-full object-cover" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-semibold">#{c.id} · {c.farmer_name}</span>
          <span className="block text-[13px] leading-snug text-soil-dark/70">
            {t(`crop_${c.crop}`)} · {c.district}
            {c.model_top ? ` · ${c.model_top.name} ${Math.round((c.model_top.confidence ?? 0) * 100)}%` : ''}
          </span>
          <span className="mt-1 flex flex-wrap gap-1.5">
            <FarmerMarks c={c} t={t} />
            <span className={`rounded-full px-2.5 py-0.5 text-[12px] font-medium ${audit ? 'bg-[#f1ede2] text-soil-dark/80' : 'bg-sky-50 text-sky-800'}`}>{reasonText(c.reason, t)}</span>
            <span className={`rounded-full px-2.5 py-0.5 text-[12px] font-medium ${c.assigned_name ? 'bg-[#eef6ea] text-[#2f6a39]' : 'bg-[#fdf5e6] text-[#9a6210]'}`}>
              {c.assigned_name ?? t('offUnassigned')}
            </span>
            <RespondBy c={c} t={t} />
          </span>
        </span>
      </button>
      {!compact && (
        <>
          <span className={`hidden w-24 shrink-0 text-right text-[13px] tabular-nums md:block ${late ? 'font-semibold text-[#b5381c]' : 'text-soil-dark/70'}`}>
            {ago(c.created_at, now, t)}
          </span>
          <span className={`hidden shrink-0 items-center gap-1 rounded-full px-3 py-1 text-[13px] font-semibold sm:inline-flex ${risk.cls}`}>
            {c.severity === 'high' && <AlertTriangle className="h-3.5 w-3.5" aria-hidden />}{t(risk.label)}
          </span>
          <button onClick={onOpen}
            className="hidden min-h-[40px] shrink-0 items-center gap-1.5 rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-white hover:bg-[#245a35] sm:flex">
            {t('offReview')} <ArrowRight className="h-4 w-4" aria-hidden />
          </button>
        </>
      )}
    </div>
  )
}

/** One answered case: the photo, who and where, what it was answered with,
 *  and when. The verdict is what the officer will be looking for. */
function AnsweredRow({ c, t, compact, active, onOpen }: {
  c: CaseListItem; t: OT; compact: boolean; active: boolean; onOpen: () => void
}) {
  const v = c.verdict
  const corrected = v?.verdict === 'corrected'
  const now = useNow()
  return (
    <button onClick={onOpen}
      className={`flex w-full items-center gap-3 rounded-2xl px-2 py-2.5 text-left transition-colors ${active ? 'bg-[#e3efd9]' : 'hover:bg-[#f8f6f0]'}`}>
      <span className="h-14 w-14 shrink-0 overflow-hidden rounded-xl bg-[#eef3e6]">
        {c.photo && <img src={c.photo} alt="" loading="lazy" className="h-full w-full object-cover" />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-semibold">#{c.id} · {c.farmer_name}</span>
        <span className="block text-[13px] leading-snug text-soil-dark/70">
          {t(`crop_${c.crop}`)} · {c.district}
          {compact && c.resolved_at ? ` · ${ago(c.resolved_at, now, t)}` : ''}
        </span>
        <span className="mt-1 flex flex-wrap gap-1.5">
          {v && (
            <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[13px] font-semibold ${
              corrected ? 'bg-[#fdf5e6] text-[#9a6210]' : 'bg-[#eef6ea] text-[#2f6a39]'}`}>
              {corrected ? <PenLine className="h-3.5 w-3.5" aria-hidden /> : <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />}
              {t(`offVerdict_${v.verdict}`)} · {v.name ?? v.final_label.replace(/_/g, ' ')}
            </span>
          )}
          {c.closed_better && (
            <span className="inline-flex items-center gap-1 rounded-full bg-[#eef6ea] px-2.5 py-0.5 text-[13px] font-semibold text-[#2f6a39]">
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> {t('offClosedBetter')}
            </span>
          )}
          {v?.referred_to_lab && (
            <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2.5 py-0.5 text-[13px] font-medium text-sky-800">
              <FlaskConical className="h-3.5 w-3.5" aria-hidden /> {t('offSentToLab')}
            </span>
          )}
        </span>
      </span>
      {!compact && (
        <>
          <span className="hidden w-40 shrink-0 whitespace-nowrap text-right text-[13px] tabular-nums text-soil-dark/70 md:block">
            {c.resolved_at ? t('offAnsweredWhen', { when: ago(c.resolved_at, now, t) }) : ''}
          </span>
          <span className="hidden min-h-[40px] shrink-0 items-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-leaf-deep ring-1 ring-soil-dark/15 sm:flex">
            {t('offView')} <ArrowRight className="h-4 w-4" aria-hidden />
          </span>
        </>
      )}
    </button>
  )
}
