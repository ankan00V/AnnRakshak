// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useMemo, useState } from 'react'
import {
  Bell, BrainCircuit, Bug, CheckCircle2, Clock, FlaskRound, Hand, HelpCircle, History, Loader2, Lock, MapPin,
  MessageSquare, PencilLine, Phone, Send, Timer, Users, X,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import type {
  CaseBundle, CaseSatellite, CaseBrief, CaseVerdict, FarmerContact, LabReferral, Lang, LiveReading, PlantClinic,
  TargetView,
} from '../api/types'
import { useAsync, useNow } from '../lib/hooks'
import { useAuth } from '../auth/AuthContext'
import { Bone, BoneLines, Card, GradCamOverlay, Loading, Pill } from '../ui/kit'
import { useToast } from '../ui/Toast'
import { OError, useOT, type OT } from '../officer/lang'
import DemoOfficerNotice from '../officer/DemoOfficerNotice'

/** Why a case is on the queue, in the officer's language. A reason the table
 *  has no words for yet still reads as words, never as a code like
 *  LIVE_FEW_VIEWS on an officer's screen. */
export const reasonText = (r: string, t: OT) => {
  const key = `offReason_${r}`
  const said = t(key)
  return said !== key ? said : (r.charAt(0) + r.slice(1).toLowerCase()).replace(/_/g, ' ')
}
/* The standalone "Expert validation" screen stood here.
 *
 * It listed the same cases as the district office's queue, opened the same
 * case view below it, and offered strictly less: no district or crop filter,
 * no bulk assign, no snooze, no keyboard triage, no saved views, no SLA
 * column. Two screens for one job, and the weaker one was where an expert
 * landed at sign-in. /expert now redirects to the queue; everything it was
 * built on is still here, and the queue has always imported it from this file.
 */

/** Evidence the photo cannot give: is the whole field losing vigour, or only
 *  the leaf in the picture? Clear Sentinel-2 / Landsat 8 scenes, newest last. */
function SatelliteEvidence({ s }: { s: CaseSatellite }) {
  const { t, date } = useOT()
  const pts = s.series.length > 1 ? s.series : []
  const means = pts.map((p) => p.mean)
  const lo = Math.min(...means, s.latest.mean)
  const hi = Math.max(...means, s.latest.mean)
  const span = hi - lo || 0.1
  const W = 260
  const H = 48
  const x = (i: number) => (pts.length < 2 ? W : (i / (pts.length - 1)) * W)
  const y = (v: number) => H - ((v - lo) / span) * (H - 6) - 3
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.mean).toFixed(1)}`).join(' ')
  const falling = s.drop || (s.change ?? 0) < 0

  return (
    <Card className="p-5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[17px] font-semibold">{t('offSatTitle')}</h2>
        <span className="text-[12px] text-soil-dark/70">
          {s.latest.source} · {s.age_days === 0 ? t('offSatToday') : t('offSatDaysAgo', { n: s.age_days })}
        </span>
      </div>

      <p className="mt-2 text-[15px]">
        <span className="text-[20px] font-semibold tabular-nums">{s.latest.mean.toFixed(2)}</span>
        {s.previous && (
          <span className="text-soil-dark/70">
            {' '}{t('offSatFrom', { v: s.previous.mean.toFixed(2), date: date(s.previous.on) })}
            {s.change != null && (
              <span className={falling ? 'text-ember font-medium' : 'text-leaf-deep font-medium'}>
                {' '}({s.change > 0 ? '+' : ''}{s.change.toFixed(2)})
              </span>
            )}
          </span>
        )}
      </p>

      {pts.length > 1 && (
        <svg viewBox={`0 0 ${W} ${H}`} className="mt-3 w-full h-12" role="img"
          aria-label={`${t('offSatTitle')}: ${s.latest.mean.toFixed(2)}`}>
          <path d={line} fill="none" stroke={falling ? '#b0472a' : '#3d6b4a'} strokeWidth="1.5"
            strokeLinecap="round" strokeLinejoin="round" />
          <circle cx={x(pts.length - 1)} cy={y(pts[pts.length - 1].mean)} r="2.5"
            fill={falling ? '#b0472a' : '#3d6b4a'} />
        </svg>
      )}

      <p className="mt-2 text-[13px] text-soil-dark/70">
        {s.drop ? t('offSatDrop') : s.quiet_stage ? t('offSatQuiet') : t('offSatFine')}
      </p>
    </Card>
  )
}


/** "Bhandara, Gondia +3" — a roving officer covers too many to list. */
function districtLabel(districts: string[], t: OT): string {
  if (districts.length === 0) return t('offNoDistrict')
  const shown = districts.slice(0, 2).join(', ')
  return districts.length > 2 ? `${shown} +${districts.length - 2}` : shown
}

/** Hand a case on: wrong speciality, a queue too long, or off for the day. */
function HandOff({ b, onHandedOff }: { b: CaseBundle; onHandedOff: (to: CaseBrief) => void }) {
  // Who else is on the books is the office's business, not every officer's: an
  // ordinary desk may give a case up, and the system decides where it goes.
  const { me } = useAuth()
  const { t } = useOT()
  const mayPlaceByName = me?.profile?.supervisor === true
  const officers = useAsync(
    () => (mayPlaceByName ? api.officers(b.farm.district) : Promise.resolve([])),
    [b.farm.district, mayPlaceByName])
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const hand = async (to: number | null) => {
    setBusy(true)
    setError(null)
    try {
      const landed = await api.reassignCase(b.case.id, to)
      setOpen(false)
      // Deliberately no reload of this case. It has left this desk, and the
      // server rightly refuses a case that is no longer this officer's to
      // read — so asking for it again answered "case not found" to the
      // officer who had just done the right thing. The reassign itself says
      // where the case went; whoever owns the screen decides what to show.
      onHandedOff(landed)
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const others = (officers.data ?? []).filter((o) => o.user_id !== b.case.assigned_to)
  return (
    <div className="relative">
      <button onClick={() => setOpen((v) => !v)} disabled={busy}
        aria-expanded={open}
        className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-3.5 text-[13px] font-semibold text-soil-dark/85 ring-1 ring-soil-dark/15 hover:bg-[#f8f6f0] disabled:opacity-50">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Users className="h-4 w-4" />}
        {b.case.assigned_name ? t('offWithName', { name: b.case.assigned_name }) : t('offUnassignedHandOn')}
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-72 rounded-2xl bg-white p-2 shadow-[0_18px_40px_-16px_rgba(43,29,18,0.45)] ring-1 ring-soil-dark/10">
          <button onClick={() => hand(null)}
            className="w-full rounded-xl px-3 py-2.5 text-left text-[14px] hover:bg-[#f8f6f0]">
            <span className="font-medium">{t('offWhoeverFreest')}</span>
            <span className="block text-[12px] text-soil-dark/70">{t('offWhoeverFreestSub')}</span>
          </button>
          {mayPlaceByName && <div className="my-1 border-t border-soil-dark/10" />}
          {mayPlaceByName && others.length === 0 && (
            <p className="px-3 py-2 text-[13px] text-soil-dark/70">{t('offNoOtherOfficer')}</p>
          )}
          {others.map((o) => (
            <button key={o.user_id} onClick={() => hand(o.user_id)}
              className="flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2.5 text-left text-[14px] hover:bg-[#f8f6f0]">
              <span>
                {o.name}
                <span className="block text-[12px] text-soil-dark/70">{districtLabel(o.districts, t)}</span>
              </span>
              <span className="text-[12px] tabular-nums text-soil-dark/70 shrink-0">{t('offNOpen', { n: o.open_cases })}</span>
            </button>
          ))}
        </div>
      )}
      {error && <p className="mt-1 text-[12px] text-ember">{error.message}</p>}
    </div>
  )
}

/** The clock on this desk. The case moves to the next eligible officer when it
 *  runs out, so the officer holding it should be able to see it rather than
 *  find out by losing the case. */
export function RespondBy({ c, t, active }: { c: CaseBrief; t: OT; active?: boolean }) {
  // A minute's tick: the last hour counts down in minutes.
  const now = useNow()
  if (c.status !== 'open' || !c.respond_by) return null
  const left = (new Date(c.respond_by).getTime() - now) / 3.6e6
  if (left > 4) return null          // plenty of time: not worth the ink
  const late = left <= 0
  return (
    <Pill tone={active ? 'dark' : late ? 'ember' : 'ochre'}>
      {late ? t('offMovingOn')
        : left < 1 ? t('offMinLeft', { n: Math.max(1, Math.round(left * 60)) })
          : t('offHoursLeft', { n: Math.round(left) })}
    </Pill>
  )
}

function useElapsed() {
  const [start] = useState(() => Date.now())
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  const s = Math.floor((now - start) / 1000)
  return { s, now, label: `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }
}

export function CaseView({ id, onBack, onResolved, onHandedOff, onTake, onSetAside }: {
  id: number; onBack: () => void; onResolved: () => void; onHandedOff: (to: CaseBrief) => void
  /** Put the case on my desk. Its result changes the case, so it is read again. */
  onTake?: () => Promise<void> | void
  /** Set the case aside until tomorrow; the queue closes it. */
  onSetAside?: () => void
}) {
  const { lang } = useOT()
  const bundle = useAsync(() => api.caseBundle(id, lang), [id, lang])
  if (bundle.loading && !bundle.data) return <CaseSkeleton />
  if (bundle.error) return <OError error={bundle.error} onRetry={bundle.reload} />
  return <CaseDetail key={id} b={bundle.data!} onBack={onBack} onHandedOff={onHandedOff}
    onTake={onTake && (async () => { await onTake(); bundle.reload() })} onSetAside={onSetAside}
    onResolved={() => { bundle.reload(); onResolved() }} />
}


/** The queue and the case, while they load. */
function CaseRowBone() {
  return (
    <Card className="p-3 flex items-center gap-3">
      <Bone className="w-10 h-10 rounded-xl shrink-0" />
      <div className="flex-1 space-y-2">
        <Bone className="h-3.5 w-3/5" />
        <Bone className="h-2.5 w-2/5 rounded-full" />
      </div>
    </Card>
  )
}

export function QueueSkeleton() {
  const { t } = useOT()
  return (
    <Loading label={t('offLoadingQueue')}>
      <ul className="space-y-2">
        {Array.from({ length: 5 }, (_, i) => <li key={i}><CaseRowBone /></li>)}
      </ul>
    </Loading>
  )
}

function CaseSkeleton() {
  const { t } = useOT()
  return (
    <Loading label={t('offLoadingCase')}>
      <div className="space-y-4">
        <Bone className="h-8 w-40" />
        <div className="grid md:grid-cols-2 gap-4">
          <Bone className="h-64 w-full rounded-2xl" />
          <Card className="p-4 space-y-3">
            <Bone className="h-4 w-36" />
            <BoneLines lines={4} />
          </Card>
        </div>
        {Array.from({ length: 2 }, (_, i) => (
          <Card key={i} className="p-4 space-y-3">
            <Bone className="h-4 w-44" />
            <BoneLines lines={3} />
          </Card>
        ))}
      </div>
    </Loading>
  )
}

/** The number to ring, as a dialler takes it. */
export const dialable = (phone: string) => phone.replace(/[^0-9+]/g, '')

/** Ring or text the farmer: the most ordinary act in extension work, and the
 *  console had no number to do it with. A number held back says what would
 *  bring it, and never reads as a farmer without a phone. */
export function CallFarmer({ phone, held, name }: {
  phone: string | null | undefined; held?: FarmerContact['phone_held']; name: string
}) {
  const { t } = useOT()
  if (held) {
    return (
      <span className="flex items-center gap-1.5 text-[13px] text-soil-dark/75">
        <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden /> {t(held === 'take_case' ? 'offPhoneTake' : 'offPhoneNotYours')}
      </span>
    )
  }
  if (!phone) {
    return <span className="text-[13px] text-soil-dark/65">{t('offNoPhone')}</span>
  }
  const pill = 'flex min-h-[44px] items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold ring-1 transition-colors'
  return (
    <span className="flex flex-wrap items-center gap-2">
      <a href={`tel:${dialable(phone)}`} aria-label={t('offCallFarmer', { name })}
        className={`${pill} bg-[#2f6a39] text-white ring-[#2f6a39] hover:bg-[#245a35]`}>
        <Phone className="h-4 w-4" aria-hidden /> {t('offCall')} <span className="font-normal tabular-nums opacity-85">{phone}</span>
      </a>
      <a href={`sms:${dialable(phone)}`} className={`${pill} bg-white text-soil-dark/85 ring-soil-dark/15 hover:bg-[#f8f6f0]`}>
        <MessageSquare className="h-4 w-4" aria-hidden /> {t('offSms')}
      </a>
    </span>
  )
}

function CaseDetail({ b, onBack, onResolved, onHandedOff, onTake, onSetAside }: {
  b: CaseBundle; onBack: () => void; onResolved: () => void; onHandedOff: (to: CaseBrief) => void
  onTake?: () => Promise<void>; onSetAside?: () => void
}) {
  const { t, tn, date, lang } = useOT()
  const { me } = useAuth()
  const timer = useElapsed()
  const [photo, setPhoto] = useState(0)
  const [showCam, setShowCam] = useState(true)
  const [taking, setTaking] = useState(false)
  const open = b.case.status === 'open'
  // Not open and not finished: the sample is out with a plant clinic and this
  // desk is the one that writes down what comes back.
  // The case can also be back in the queue while the sample is still away,
  // because the farmer said it got worse: then the desk owes a verdict now and
  // a result later, and both forms are here.
  const sampleOut = b.lab_referral?.status === 'pending'
  const waitingOnLab = b.case.status === 'pending_lab' && sampleOut
  // Held here and not in the form: recording a result reloads the case, the
  // referral stops being pending, and the form goes — with the only sentence
  // that said whether the laboratory disagreed.
  const [labOutcome, setLabOutcome] = useState<LabOutcome | null>(null)
  const justRecorded = labOutcome !== null && labOutcome.referralId === b.lab_referral?.id
  const top = b.model.hypotheses[0]
  const audit = b.case.reason === 'AI_AUDIT'
  const mine = b.case.assigned_to !== null && b.case.assigned_to === me?.id
  const boss = me?.profile?.supervisor === true
  // Taking is for a case nobody holds, or one already mine (it restarts my
  // clock). A colleague's case is moved by a supervisor, by name.
  // The shared demo officer moves no case at all (DemoOfficerNotice), so it is
  // not offered a take, a set-aside or a hand-on the server would refuse.
  const demo = me?.is_demo === true
  const mayTake = open && !demo && !!onTake && (b.case.assigned_to === null || mine)
  const live = b.model.live_reading
  // What the deployed model would answer, when it would answer: chosen for the
  // officer already, so confirming it is one press.
  const suggested = live?.outcome === 'retake' ? NEW_PHOTO
    : live && (live.outcome === 'advise' || live.outcome === 'clarify') && live.target ? live.target : top?.id

  const pctOf = (c: number | null | undefined) => Math.round((c ?? 0) * 100)
  const take = async () => {
    if (!onTake) return
    setTaking(true)
    try { await onTake() } finally { setTaking(false) }
  }
  const action = 'flex min-h-[44px] items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold ring-1 transition-colors disabled:opacity-60'

  return (
    <div className="space-y-5">
      {/* Who, where, why, and the clock — the line an officer reads before the photo. */}
      <Card className="p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-instrument-serif text-[34px] leading-none text-[#1d3a24]">{t('offCaseN', { id: b.case.id })}</h1>
              <span className={`rounded-full px-3 py-1 text-[13px] font-semibold ${
                open ? 'bg-[#fdf5e6] text-[#9a6210]' : waitingOnLab ? 'bg-[#e8f1fa] text-[#1d5a8a]' : 'bg-[#eef6ea] text-[#2f6a39]'}`}>
                {t(open ? 'offOpen' : waitingOnLab ? 'offWithLab' : 'offResolved')}
              </span>
            </div>
            <p className="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[14px] text-soil-dark/75">
              <MapPin className="h-4 w-4 shrink-0" aria-hidden />
              <Link to={`/officer/farm/${b.farm.id}`} className="font-semibold text-soil-dark hover:text-leaf-deep hover:underline underline-offset-2">
                {b.farm.farmer_name}
              </Link>
              <span>· {b.farm.crop_name} · {b.farm.district} · {b.farm.stage_name}, {b.farm.das} {t('offDays')} · {b.farm.area_acres} {t('offAcres')}</span>
            </p>
            <p className={`mt-2.5 inline-flex rounded-full px-3 py-1 text-[13px] font-medium ${audit ? 'bg-[#f1ede2] text-soil-dark/85' : 'bg-sky-50 text-sky-800'}`}>
              {t('offHereBecause', { reason: reasonText(b.case.reason, t) })}
            </p>
            {audit && <p className="mt-2 max-w-prose text-[13px] leading-relaxed text-soil-dark/75">{t('offAuditExplain')}</p>}
          </div>
          <button onClick={onBack} aria-label={t('offCloseCase')}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[#f8f6f0] text-soil-dark/70 hover:bg-[#f1ede2] hover:text-soil-dark">
            <X className="h-5 w-5" />
          </button>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-soil-dark/[0.07] pt-4">
          <CallFarmer phone={b.farm.phone} held={b.farm.phone_held} name={b.farm.farmer_name} />
        </div>
        {open && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className={`flex min-h-[36px] items-center gap-1.5 rounded-full px-3.5 text-[14px] font-semibold tabular-nums ${
              timer.s > 180 ? 'bg-[#fdf0ed] text-[#b5381c]' : 'bg-[#eef6ea] text-[#2f6a39]'}`}>
              <Timer className="h-4 w-4" aria-hidden /> {timer.label} <span className="font-normal opacity-75">{t('offTarget3')}</span>
            </span>
            {b.case.respond_by && (
              <span className="text-[13px] text-soil-dark/75">
                {new Date(b.case.respond_by).getTime() > timer.now
                  ? t('offAnswerBy', { time: new Date(b.case.respond_by).toLocaleTimeString(`${lang}-IN`, { hour: '2-digit', minute: '2-digit' }) })
                  : t('offPastItsTime')}
                {b.case.handovers > 0 && tn('offDesksBefore', b.case.handovers)}
              </span>
            )}
            {/* Taking a case and setting it aside were keyboard-only (a and
                s), so on a tablet or a phone neither could be done at all. */}
            <span className="ml-auto flex flex-wrap items-center gap-2">
              {mayTake && (
                <button onClick={() => void take()} disabled={taking} title={t('offTakeItTitle')}
                  className={`${action} bg-[#1d4a2c] text-white ring-[#1d4a2c] hover:bg-[#245a35]`}>
                  {taking ? <Loader2 className="h-4 w-4 animate-spin" /> : <Hand className="h-4 w-4" aria-hidden />} {t('offTakeIt')}
                </button>
              )}
              {onSetAside && !demo && (
                <button onClick={onSetAside} title={t('offSetAsideTitle')}
                  className={`${action} bg-white text-soil-dark/85 ring-soil-dark/15 hover:bg-[#f8f6f0]`}>
                  <Clock className="h-4 w-4" aria-hidden /> {t('offSetAside')}
                </button>
              )}
              {!demo && <HandOff b={b} onHandedOff={onHandedOff} />}
            </span>
          </div>
        )}
      </Card>

      <div className="grid gap-5 xl:grid-cols-[1.15fr_1fr]">
        <Card className="p-2">
          {b.photos.length > 0 ? (
            <>
              <div className="relative aspect-[4/3] w-full overflow-hidden rounded-[18px] bg-[#eef3e6]">
                <img src={b.photos[photo]} alt="" className="h-full w-full object-cover" />
                {showCam && b.heatmaps?.[photo] && <GradCamOverlay heatmap={b.heatmaps[photo]!} />}
                {b.heatmaps?.[photo] && (
                  <button onClick={() => setShowCam((v) => !v)} aria-pressed={showCam}
                    className="absolute bottom-3 left-3 rounded-full bg-black/60 px-3 py-1.5 text-[13px] text-white backdrop-blur-sm">
                    {showCam ? t('offHideCam') : t('offShowCam')}
                  </button>
                )}
                {b.photos.length > 1 && (
                  <span className="absolute right-3 top-3 rounded-full bg-black/60 px-2.5 py-1 text-[12px] font-medium text-white tabular-nums">
                    {photo + 1} / {b.photos.length}
                  </span>
                )}
              </div>
              {b.photos.length > 1 && (
                <div className="flex gap-2 px-1 pb-1 pt-2">
                  {b.photos.map((p, i) => (
                    <button key={p} onClick={() => setPhoto(i)} aria-label={t('offPhotoN', { n: i + 1 })}
                      className={`h-16 w-16 overflow-hidden rounded-xl ring-2 transition ${i === photo ? 'ring-[#d29a3a]' : 'ring-transparent opacity-80 hover:opacity-100'}`}>
                      <img src={p} alt="" className="h-full w-full object-cover" />
                    </button>
                  ))}
                </div>
              )}
            </>
          ) : (
            <div className="flex aspect-[4/3] flex-col items-center justify-center gap-1 rounded-[18px] bg-[#f8f6f0] px-6 text-center">
              <p className="text-[15px] font-semibold text-soil-dark/80">{t('offNoPhoto')}</p>
              <p className="text-[13px] leading-relaxed text-soil-dark/70">{t('offNoPhotoSub')}</p>
            </div>
          )}
        </Card>

        <div className="space-y-5">
          <Card className="p-5">
            <h2 className="flex items-center gap-2 text-[17px] font-semibold">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#eef3e6] text-[#2f6a39]"><BrainCircuit className="h-5 w-5" aria-hidden /></span>
              {t('offModelThinks')}
              {b.model.is_stub && <span className="rounded-full bg-[#fdf5e6] px-2.5 py-0.5 text-[12px] font-semibold text-[#9a6210]">{t('offDemoModel')}</span>}
            </h2>
            {b.model.hypotheses.length === 0 ? (
              <p className="mt-3 text-[14px] text-soil-dark/75">{t('offNoModelOutput')}</p>
            ) : (
              <ul className="mt-4 space-y-3">
                {b.model.hypotheses.map((h, i) => (
                  <li key={h.id}>
                    <div className="flex items-baseline justify-between gap-3 text-[14px]">
                      <span className={i === 0 ? 'font-semibold' : 'text-soil-dark/85'}>{h.name}</span>
                      <span className={`tabular-nums ${i === 0 ? 'font-semibold' : 'text-soil-dark/70'}`}>{pctOf(h.confidence)}%</span>
                    </div>
                    <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-soil-dark/[0.07]">
                      <div className={`h-full rounded-full ${i === 0 ? 'bg-[#2f6a39]' : 'bg-[#2f6a39]/30'}`} style={{ width: `${pctOf(h.confidence)}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {live && <LiveReadingNote r={live} />}
            {b.model.version && (
              <details className="mt-3 text-[12px] text-soil-dark/65">
                <summary className="cursor-pointer select-none hover:text-soil-dark/85">{t('offModelVersion')}</summary>
                <p className="mt-1 break-all">{b.model.version}</p>
              </details>
            )}
          </Card>

          {b.farmer_report.length > 0 && (
            <Card className="bg-[#fdf0ed] p-5">
              <h2 className="flex items-center gap-2 text-[16px] font-semibold text-[#9a2f17]">
                <HelpCircle className="h-5 w-5" aria-hidden /> {t('offFarmerReported')}
              </h2>
              {b.farmer_report.map((r, i) => (
                <p key={i} className="mt-2 rounded-xl bg-white/70 p-3 text-[15px] leading-relaxed">“{r.answer}”</p>
              ))}
            </Card>
          )}

          {b.doubt_doctor.length > 0 && (
            <Card className="bg-[#fdf5e6] p-5">
              <h2 className="flex items-center gap-2 text-[16px] font-semibold text-[#7a4f12]">
                <HelpCircle className="h-5 w-5" aria-hidden /> {t('offFarmerFieldAnswer')}
              </h2>
              {b.doubt_doctor.map((d, i) => (
                <div key={i} className="mt-2 rounded-xl bg-white/70 p-3 text-[14px]">
                  <p className="text-soil-dark/75">“{d.question}”</p>
                  <p className="mt-1 text-[15px] font-semibold">→ {d.answer === 'unknown' ? t('offCantTell') : d.answer === 'yes' ? t('offYes') : d.answer === 'no' ? t('offNo') : d.answer}</p>
                </div>
              ))}
            </Card>
          )}
        </div>
      </div>

      {/* The rest of the field's story: what the traps say, what the app has
          already warned about, and what this farm has had before. */}
      <Card className="p-5">
        <h2 className="text-[17px] font-semibold">{t('offThisFarm')}</h2>
        <div className="mt-3 grid gap-3 md:grid-cols-3">
          <div className="rounded-2xl bg-[#f8f6f0] p-4">
            <h3 className="flex items-center gap-1.5 text-[14px] font-semibold"><Bug className="h-4 w-4 text-[#2f6a39]" aria-hidden /> {t('offTrapCounts')}</h3>
            {b.trap_readings.length === 0 ? <p className="mt-2 text-[14px] text-soil-dark/70">{t('offNoneRecorded')}</p> : (
              <ul className="mt-2 space-y-1.5 text-[14px]">
                {b.trap_readings.slice(0, 5).map((r, i) => (
                  <li key={i} className="flex justify-between gap-2 tabular-nums">
                    <span className="text-soil-dark/75">{date(r.recorded_on)}</span>
                    <span className={r.per_trap_night >= 8 ? 'font-semibold text-[#b5381c]' : ''}>{t('offPerTrapNight', { n: r.per_trap_night })}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="rounded-2xl bg-[#f8f6f0] p-4">
            <h3 className="flex items-center gap-1.5 text-[14px] font-semibold"><Bell className="h-4 w-4 text-[#2f6a39]" aria-hidden /> {t('offRecentAlerts')}</h3>
            {b.recent_alerts.length === 0 ? <p className="mt-2 text-[14px] text-soil-dark/70">{t('offNone')}</p> : (
              <ul className="mt-2 space-y-1.5 text-[14px]">
                {b.recent_alerts.slice(0, 5).map((a) => (
                  <li key={a.id}>
                    <span className="block truncate font-medium">{a.name}</span>
                    <span className="block text-[12px] text-soil-dark/70">{triggerWord(a.trigger, t)} · {outcomeWord(a.outcome, t)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="rounded-2xl bg-[#f8f6f0] p-4">
            <h3 className="flex items-center gap-1.5 text-[14px] font-semibold"><History className="h-4 w-4 text-[#2f6a39]" aria-hidden /> {t('offHistoryFollowups')}</h3>
            <ul className="mt-2 space-y-1.5 text-[14px]">
              {b.farm_history.map((h, i) => (
                <li key={i}>
                  <span>{labelName(h.final_label, b.candidate_labels, t)}</span>{' '}
                  <span className="text-soil-dark/70">· {t(`offVerdict_${h.verdict}`)}</span>
                </li>
              ))}
              {b.followups.map((f, i) => (
                <li key={`f${i}`} className="text-soil-dark/80">
                  {t('offFollowupLine', { date: date(f.due_on), answer: f.response ? f.response.replace(/_/g, ' ') : t('offPending') })}
                </li>
              ))}
              {b.farm_history.length === 0 && b.followups.length === 0 && <li className="text-soil-dark/70">{t('offFirstProblem')}</li>}
            </ul>
          </div>
        </div>
      </Card>

      {b.satellite && <SatelliteEvidence s={b.satellite} />}

      {open ? <Decision b={b} top={suggested} elapsed={timer.s} onResolved={onResolved} />
        : !waitingOnLab && b.verdict && <VerdictCard b={b} v={b.verdict} mayAmend={boss} onAmended={onResolved} />}
      {/* What was sent where, kept visible after the result is in: the case
          record has to say which clinic answered, not only what they said. */}
      {justRecorded && <LabOutcomeCard o={labOutcome!} />}
      {sampleOut && !justRecorded ? (
        <LabResult b={b} onWithdrawn={onResolved} onRecorded={(o) => { setLabOutcome(o); onResolved() }} />
      ) : !sampleOut && b.lab_referral && <ReferralCard r={b.lab_referral} />}

      {b.icar_referral?.length > 0 && <IcarReferral b={b} />}
    </div>
  )
}

/** The queue was re-read after a model shipped (app/redecide.py). What the
 *  deployed model makes of this photo now, said plainly, beside what the
 *  older one said when the farmer sent it. Nothing has reached the farmer:
 *  the decision below is still the officer's. */
function LiveReadingNote({ r }: { r: LiveReading }) {
  const { t } = useOT()
  const said = r.outcome === 'retake' ? t('offLiveRetake')
    : r.outcome === 'escalate' ? t('offLiveEscalate', { reason: reasonText(r.reason, t) })
      : t('offLiveAdvise', { name: r.name ?? r.target ?? t('offLiveADiagnosis'), pct: Math.round(r.confidence * 100) })
  return (
    <div className="mt-4 rounded-2xl bg-[#eef6ea] p-3.5 text-[14px] text-[#24502d]">
      <p className="font-semibold">
        {(r.photos ?? 1) > 1 ? t('offLiveRereadAll', { n: r.photos ?? 1 }) : t('offLiveRereadOne')}
      </p>
      <p className="mt-1">{said}</p>
    </div>
  )
}

/** A label's name as the officer reads it: the knowledge base's own, or the
 *  verdicts that sit outside it. */
function labelName(id: string, labels: TargetView[], t: OT): string {
  if (id === 'healthy') return t('offHealthyOption')
  if (id === 'other') return t('offOtherOption')
  if (id === NEW_PHOTO) return t('offNewPhotoOption')
  return labels.find((c) => c.id === id)?.name ?? id.replace(/_/g, ' ')
}

export const triggerWord = (trigger: string, t: OT) => {
  const key = `offTrig_${trigger}`
  const said = t(key)
  return said === key ? trigger : said
}
export const outcomeWord = (outcome: string | null, t: OT) => t(`offOutcome_${outcome ?? 'open'}`)

/** The verdict on a resolved case, read back: what was decided, by whom and
 *  when. A resolved case used to show the word "Resolved" and nothing else,
 *  so nobody could see what a colleague had told the farmer — or correct it. */
function VerdictCard({ b, v, mayAmend, onAmended }: {
  b: CaseBundle; v: CaseVerdict; mayAmend: boolean; onAmended: () => void
}) {
  const { t, date } = useOT()
  const [amending, setAmending] = useState(false)
  const modelName = v.model_label ? labelName(v.model_label, b.candidate_labels, t) : null
  // With the year: an officer opens answers from past seasons too.
  const day = (iso: string | null) => date(iso, { day: 'numeric', month: 'short', year: 'numeric' })
  return (
    <Card className="space-y-3 bg-[#eef6ea] p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold text-[#2f6a39]">
        <CheckCircle2 className="h-5 w-5" aria-hidden /> {t('offResolvedTitle')}
      </h2>
      <p className="font-instrument-serif text-[28px] leading-tight text-[#1d3a24]">
        {v.final_name ?? labelName(v.final_label, b.candidate_labels, t)}
      </p>
      <p className="text-[14px] text-soil-dark/80">
        {t('offVerdictBy', { verdict: t(`offVerdict_${v.verdict}`), name: v.expert_name, date: day(v.on) })}
        {v.amended_at && <span className="ml-2 rounded-full bg-[#fdf5e6] px-2.5 py-0.5 text-[12px] font-semibold text-[#9a6210]">{t('offAmendedOn', { date: day(v.amended_at) })}</span>}
      </p>
      {modelName && v.model_label !== v.final_label && (
        <p className="text-[14px] text-soil-dark/70">{t('offModelSaid', { name: modelName })}</p>
      )}
      {v.notes && <p className="whitespace-pre-line rounded-xl bg-white/75 p-3 text-[15px] leading-relaxed">“{v.notes}”</p>}
      {v.referred_to_lab && (
        <p className="flex items-center gap-1.5 text-[14px] text-soil-dark/80"><FlaskRound className="h-4 w-4" aria-hidden /> {t('offReferredToLab')}</p>
      )}
      {mayAmend && !amending && (
        <button onClick={() => setAmending(true)}
          className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-soil-dark/85 ring-1 ring-soil-dark/15 hover:bg-[#f8f6f0]">
          <PencilLine className="h-4 w-4" aria-hidden /> {t('offAmend')}
        </button>
      )}
      {amending && <Amend b={b} v={v} onCancel={() => setAmending(false)} onDone={() => { setAmending(false); onAmended() }} />}
    </Card>
  )
}

/** The language a note is written in, when the console's language says so.
 *  Only Hindi and Marathi need saying: they share a script, and every other
 *  script names its own language to the translator. */
export const noteLang = (lang: Lang): Lang | null => (lang === 'hi' || lang === 'mr' ? lang : null)

/** A supervisor changes a verdict, with a reason that goes on the record. */
function Amend({ b, v, onCancel, onDone }: { b: CaseBundle; v: CaseVerdict; onCancel: () => void; onDone: () => void }) {
  const { t, lang } = useOT()
  const { say } = useToast()
  const demo = useAuth().me?.is_demo === true
  const [label, setLabel] = useState(v.final_label)
  // Starts from what the farmer reads now: left empty, correcting only the
  // name wiped the expert's advice off the farmer's screen.
  const before = (v.notes ?? '').trim()
  const [notes, setNotes] = useState(before)
  // A sample that went cannot be unsent, so the box is only for one that has not gone.
  const mayRefer = !v.referred_to_lab && !b.lab_referral
  const [lab, setLab] = useState(false)
  const [labId, setLabId] = useState(b.labs[0]?.id ?? '')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = await api.amendCase(b.case.id, {
        final_label: label, notes: notes.trim() || null, notes_lang: noteLang(lang),
        referred_to_lab: lab || v.referred_to_lab, lab_id: lab ? labId || null : null, reason: reason.trim(),
      })
      say(t('offAmendDone', { withdrawn: r.withdrawn_alerts, spread: r.spread_alerts }))
      onDone()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  // Something has to change, and the record has to say why.
  const changed = label !== v.final_label || notes.trim() !== before || lab
  const ready = changed && reason.trim().length >= 3 && !(label === 'other' && !notes.trim())
  return (
    <div className="space-y-3 rounded-2xl bg-white p-4 ring-1 ring-soil-dark/10">
      <p className="text-[13px] leading-relaxed text-soil-dark/75">{t('offAmendHelp')}</p>
      <LabelSelect b={b} value={label} onChange={setLabel} top={v.model_label ?? undefined} />
      <label className="block text-[13px] font-semibold text-soil-dark/80">
        {label === 'other' ? t('offWhatIsIt') : t('offNoteToFarmer')}
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2}
          className="mt-1.5 w-full rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]" />
        <span className="mt-1 block text-[12px] font-normal text-soil-dark/65">{t('offNoteTranslated')}</span>
      </label>
      {mayRefer && <LabPicker b={b} on={lab} onToggle={setLab} labId={labId} onPick={setLabId} />}
      <label className="block text-[13px] font-semibold text-soil-dark/80">
        {t('offAmendReason')}
        <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={400} className={DFIELD} />
      </label>
      {error && <OError error={error} />}
      {demo && <DemoOfficerNotice />}
      <div className="flex flex-wrap gap-2">
        {!demo && (
          <button onClick={() => void save()} disabled={busy || !ready}
            className="flex min-h-[48px] items-center gap-2 rounded-full bg-[#1d4a2c] px-5 text-[15px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />} {t('offAmendSave')}
          </button>
        )}
        <button onClick={onCancel} className="min-h-[48px] rounded-full px-4 text-[14px] text-soil-dark/75 hover:text-soil-dark">
          {t('offCancel')}
        </button>
      </div>
    </div>
  )
}

const DFIELD = 'mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'

/** The verdict that asks the farmer for another photo: the photo could not be
 *  read, which says nothing about whether the model was right. */
const NEW_PHOTO = 'new_photo'

const VERDICT_WORDS = { title: 'offFinalDiagnosis', choose: 'offChooseDiagnosis', healthy: 'offHealthyOption' }

/** Every diagnosis an officer may give, the photo-diagnosable first, then the
 *  ones that sit outside the model's list. `newPhoto` offers asking the farmer
 *  for another photo: a first verdict's choice, not an amendment's. `words`
 *  are the keys it speaks with: a laboratory's finding is asked for the same
 *  way, in a laboratory's terms. */
function LabelSelect({ b, value, onChange, top, newPhoto = false, words = VERDICT_WORDS }: {
  b: CaseBundle; value: string; onChange: (v: string) => void; top?: string; newPhoto?: boolean; words?: typeof VERDICT_WORDS
}) {
  const { t } = useOT()
  const groups = useMemo(() => {
    const photo = b.candidate_labels.filter((c) => c.tier === 'diagnosable')
    const insp = b.candidate_labels.filter((c) => c.tier !== 'diagnosable')
    return [['offPhotoDiagnosable', photo], ['offNeedsInspection', insp]] as const
  }, [b.candidate_labels])
  return (
    <label className="block text-[13px] font-semibold text-soil-dark/80">
      {t(words.title)}
      <select value={value} onChange={(e) => onChange(e.target.value)} className={DFIELD}>
        {!value && <option value="" disabled>{t(words.choose)}</option>}
        {groups.map(([g, items]) => items.length > 0 && (
          <optgroup key={g} label={t(g)}>
            {items.map((c) => <option key={c.id} value={c.id}>{c.name}{c.id === top ? t('offModelTopGuess') : ''}</option>)}
          </optgroup>
        ))}
        {/* The model only knows what it was trained on. A crop can be fine,
            and a real problem can sit outside the knowledge base entirely. */}
        <optgroup label={t('offNeither')}>
          <option value="healthy">{t(words.healthy)}</option>
          <option value="other">{t('offOtherOption')}</option>
          {newPhoto && <option value={NEW_PHOTO}>{t('offNewPhotoOption')}</option>}
        </optgroup>
      </select>
    </label>
  )
}

function Decision({ b, top, elapsed, onResolved }: { b: CaseBundle; top?: string; elapsed: number; onResolved: () => void }) {
  const { t, lang } = useOT()
  // The verdict is recorded under the signed-in expert (the server takes the name from the session).
  const { me } = useAuth()
  const name = me?.name ?? ''
  // No default beyond the model's own guess: pre-filling some other label would nudge the reviewer.
  const [label, setLabel] = useState(top && (top === NEW_PHOTO || b.candidate_labels.some((c) => c.id === top)) ? top : '')
  const [notes, setNotes] = useState('')
  const [lab, setLab] = useState(false)
  // The farmer's own district first (the server orders the list), so the
  // default is the centre they can actually reach.
  const [labId, setLabId] = useState(b.labs[0]?.id ?? '')
  const sampleOut = b.lab_referral?.status === 'pending'
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<{
    verdict: string; spread: number; secs: number; label: string; km: number; lab: LabReferral | null
  } | null>(null)
  const [error, setError] = useState<Error | null>(null)

  const submit = async () => {
    if (!label) return
    setBusy(true)
    setError(null)
    try {
      const r = await api.resolveCase(b.case.id, {
        verdict: label === top ? 'confirmed' : 'corrected', final_label: label, expert_name: name,
        notes: notes || null, notes_lang: noteLang(lang), referred_to_lab: lab, lab_id: lab ? labId || null : null,
      })
      // The radius the server warned within, not a number this screen
      // carried in its own words.
      setDone({ verdict: r.verdict, spread: r.spread_alerts, secs: elapsed, label, km: r.radius_km, lab: r.lab_referral })
      onResolved()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  if (done) {
    return (
      <Card className="bg-[#eef6ea] p-5 lg:p-6">
        <p className="flex items-center gap-2 text-[17px] font-semibold text-[#2f6a39]">
          <CheckCircle2 className="w-5 h-5" />
          {t('offDoneIn', {
            verdict: done.label === NEW_PHOTO ? t('offNewPhotoAsked') : t(`offVerdict_${done.verdict}`),
            time: `${Math.floor(done.secs / 60)}:${String(done.secs % 60).padStart(2, '0')}`,
          })}
        </p>
        <ul className="mt-3 space-y-1.5 text-[14px] text-soil-dark/85">
          {done.label === 'healthy' ? (
            <>
              <li>• {t('offDoneHealthy1')}</li>
              <li>• {t('offDoneHealthy2')}</li>
            </>
          ) : done.label === NEW_PHOTO ? (
            <>
              <li>• {t('offDoneNewPhoto1')}</li>
              <li>• {t('offDoneNewPhoto2')}</li>
            </>
          ) : done.label === 'other' ? (
            <>
              <li>• {t('offDoneOther1')}</li>
              <li>• {t('offDoneOther2')}</li>
            </>
          ) : (
            <>
              <li>• {t('offDoneSick1')}</li>
              <li>• {t('offDoneSick2', { n: done.spread, crop: b.farm.crop_name, km: done.km })}</li>
              <li>• {t('offDoneSick3')}</li>
            </>
          )}
          {done.lab?.lab && (
            <li>• {t('offLabSent', { name: done.lab.lab.name })}</li>
          )}
        </ul>
      </Card>
    )
  }

  return (
    <Card className="space-y-4 p-5 ring-2 ring-[#4b8b3b]/30 lg:p-6">
      <div>
        <h2 className="text-[20px] font-semibold tracking-tight">{t('offYourDecision')}</h2>
        <p className="mt-1 text-[14px] text-soil-dark/70">{t('offYourDecisionSub')}</p>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <LabelSelect b={b} value={label} onChange={setLabel} top={top} newPhoto />
        <label className="block text-[13px] font-semibold text-soil-dark/80">
          {t('offReviewingExpert')}
          <input value={name} readOnly aria-readonly className={`${DFIELD} bg-soil-dark/[0.05] text-soil-dark/80`} />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-soil-dark/80">
        {label === 'other' ? t('offWhatIsIt') : t('offNoteToFarmer')}
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2}
          placeholder={label === 'other' ? t('offOtherPlaceholder') : undefined}
          className={`mt-1.5 w-full rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5 text-[14px] font-normal ring-1 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b] ${
            label === 'other' && !notes.trim() ? 'ring-[#b5381c]/50' : 'ring-soil-dark/10'}`} />
        <span className="mt-1 block text-[12px] font-normal text-soil-dark/65">{t('offNoteTranslated')}</span>
      </label>
      {label === 'healthy' && (
        <p className="rounded-2xl bg-[#eef6ea] p-3.5 text-[14px] text-[#2f5a24]">{t('offHealthyNote')}</p>
      )}
      {label === NEW_PHOTO && (
        <p className="rounded-2xl bg-[#eef6ea] p-3.5 text-[14px] text-[#2f5a24]">{t('offNewPhotoNote')}</p>
      )}
      {label === 'other' && (
        <p className="rounded-2xl bg-[#fdf5e6] p-3.5 text-[14px] text-[#7a4f12]">{t('offOtherNote')}</p>
      )}
      {/* One sample at a time: a second referral would orphan the first. */}
      {sampleOut ? (
        <p className="rounded-2xl bg-[#e8f1fa] px-3.5 py-3 text-[14px] text-[#1d5a8a]">
          {t('offLabAlready', { name: b.lab_referral?.lab?.name ?? t('offLabTheLab') })}
        </p>
      ) : <LabPicker b={b} on={lab} onToggle={setLab} labId={labId} onPick={setLabId} />}
      {error && <OError error={error} />}
      {me?.is_demo ? <DemoOfficerNotice /> : (
        <button onClick={submit} disabled={busy || !label || !name.trim() || (label === 'other' && !notes.trim())}
          className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-full bg-[#1d4a2c] text-[16px] font-semibold text-white shadow-[0_12px_24px_-14px_rgba(29,74,44,0.8)] hover:bg-[#245a35] disabled:opacity-50 disabled:shadow-none">
          {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
          {label === 'healthy' ? t('offRecordHealthy')
            : label === NEW_PHOTO ? t('offAskNewPhoto')
            : label === 'other' ? t('offRecordRefer')
              : label === top ? t('offConfirmModel') : t('offCorrectSend')}
        </button>
      )}
    </Card>
  )
}

/** Sending a sample: the box, and then which clinic. Ticking the box used to
 *  be the whole referral; now it names the clinic, and the case stays open
 *  until the clinic answers. */
function LabPicker({ b, on, onToggle, labId, onPick }: {
  b: CaseBundle; on: boolean; onToggle: (v: boolean) => void; labId: string; onPick: (id: string) => void
}) {
  const { t } = useOT()
  const chosen = b.labs.find((l) => l.id === labId)
  return (
    <div className="rounded-2xl bg-[#f8f6f0] p-1">
      <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 px-2.5 text-[14px]">
        <input type="checkbox" checked={on} onChange={(e) => onToggle(e.target.checked)} className="h-4 w-4 accent-[#2f6a39]" />
        <FlaskRound className="w-4 h-4 text-soil-dark/70" aria-hidden /> {t('offReferLab')}
      </label>
      {on && (
        <div className="space-y-2 px-2.5 pb-2.5">
          <label className="block text-[13px] font-semibold text-soil-dark/80">
            {t('offLabWhere')}
            <select value={labId} onChange={(e) => onPick(e.target.value)} className={DFIELD}>
              {b.labs.map((l) => (
                <option key={l.id} value={l.id}>{l.in_district ? t('offLabInDistrict', { name: l.name }) : l.name}</option>
              ))}
            </select>
          </label>
          {chosen && <ClinicLines c={chosen} />}
          <p className="text-[13px] text-[#1d5a8a]">{t('offLabWaitsNote')}</p>
        </div>
      )}
    </div>
  )
}

/** Address, telephone and where the entry was read from. A KVK that publishes
 *  no number of its own shows its university's — the officer must have somebody
 *  to ring before telling a farmer to travel. */
function ClinicLines({ c }: { c: PlantClinic }) {
  const { t } = useOT()
  const tel = (n: string) => `tel:${dialable(n)}`
  return (
    <div className="rounded-xl bg-white/70 p-3 text-[13px] leading-relaxed text-soil-dark/80">
      <p>{c.address ?? t('offLabNoAddress', { district: c.district })}</p>
      <p>
        {c.phone ? <a className="font-semibold text-leaf-deep" href={tel(c.phone)}>{c.phone}</a>
          : c.university?.phone ? (
            <>{t('offLabNoLine', { name: c.university.name })}{' '}
              <a className="font-semibold text-leaf-deep" href={tel(c.university.phone)}>{c.university.phone}</a>
            </>
          ) : null}
        {c.email && <> · {c.email}</>}
      </p>
      <p className="mt-1 text-[12px] text-soil-dark/60">{t('offLabDirectory', { source: c.source })}</p>
    </div>
  )
}

/** The referral itself, once it exists: who sent what where, and the answer. */
function ReferralCard({ r }: { r: LabReferral }) {
  const { t, date } = useOT()
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold">
        <FlaskRound className="h-5 w-5 text-[#1d5a8a]" aria-hidden /> {t('offLabReferral')}
      </h2>
      <p className="mt-1 text-[13px] text-soil-dark/70">
        {t('offLabReferredBy', { name: r.referred_by })}{r.referred_at && ` · ${date(r.referred_at)}`}
      </p>
      {r.lab && <div className="mt-3"><ClinicLines c={r.lab} /></div>}
      {r.status === 'cancelled' && (
        <p className="mt-3 rounded-2xl bg-[#f8f6f0] p-4 text-[14px] text-soil-dark/80">
          {t('offLabNoResultCame')}{r.result_notes && `: ${r.result_notes}`}
        </p>
      )}
      {r.status === 'result_recorded' && (
        <div className="mt-3 rounded-2xl bg-[#eef6ea] p-4 text-[14px]">
          <p className="font-semibold text-[#2f6a39]">{t('offLabResultIs', { name: r.result_name ?? r.result_label ?? '' })}</p>
          {r.result_notes && <p className="mt-1 leading-relaxed text-soil-dark/85">{r.result_notes}</p>}
          <p className="mt-1 text-[13px] text-soil-dark/70">
            {t('offLabRecordedBy', { name: r.result_by ?? '' })}{r.result_at && ` · ${date(r.result_at)}`}
          </p>
        </div>
      )}
    </Card>
  )
}

interface LabOutcome { referralId: number; changed: boolean; name: string | null; stillOpen: boolean }

/** What recording a result did, for as long as the officer has the case up. */
function LabOutcomeCard({ o }: { o: LabOutcome }) {
  const { t } = useOT()
  return (
    <Card className="bg-[#eef6ea] p-5 lg:p-6">
      <p className="flex items-center gap-2 text-[17px] font-semibold text-[#2f6a39]">
        <CheckCircle2 className="h-5 w-5" /> {t('offLabRecorded')}{o.name ? `: ${o.name}` : ''}
      </p>
      <ul className="mt-3 space-y-1.5 text-[14px] text-soil-dark/85">
        {o.stillOpen
          ? <li>• {t('offLabToldOpen')}</li>
          : <li>• {t('offLabToldClosed')}</li>}
        {o.changed
          ? <li>• {t('offLabDisagreed')}</li>
          : <li>• {t('offLabAgreed')}</li>}
      </ul>
    </Card>
  )
}

/** Writing down what the clinic said. This is the half of a referral that used
 *  not to exist: the result can disagree with the officer who sent the sample,
 *  and when it does it amends the verdict the farmer was given. */
function LabResult({ b, onRecorded, onWithdrawn }: {
  b: CaseBundle; onRecorded: (o: LabOutcome) => void; onWithdrawn: () => void
}) {
  const { t, lang } = useOT()
  const demo = useAuth().me?.is_demo === true
  const r = b.lab_referral!
  const [label, setLabel] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  /** The way out when no answer is coming, so a lost sample cannot hold a
   *  farmer's case open for ever. What is typed in the notes says why. */
  const withdraw = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.withdrawReferral(b.case.id, notes.trim() || null)
      onWithdrawn()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const submit = async () => {
    if (!label) return
    setBusy(true)
    setError(null)
    try {
      const out = await api.recordLabResult(b.case.id, label, notes.trim() || null, noteLang(lang))
      onRecorded({ referralId: r.id, changed: out.label_changed, name: out.result_name, stillOpen: out.case_open })
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="space-y-4 p-5 ring-2 ring-[#1d5a8a]/25 lg:p-6">
      <div>
        <h2 className="flex items-center gap-2 text-[20px] font-semibold tracking-tight">
          <FlaskRound className="h-5 w-5 text-[#1d5a8a]" aria-hidden /> {t('offLabAsk')}
        </h2>
        <p className="mt-1 text-[14px] text-soil-dark/70">
          {t('offLabSentTo', { lab: r.lab?.name ?? t('offLabTheLab'), name: r.referred_by })}{' '}
          {t(b.case.status === 'open' ? 'offLabStaysOpen' : 'offLabCloses')}
        </p>
      </div>
      {r.lab && <ClinicLines c={r.lab} />}
      <LabelSelect b={b} value={label} onChange={setLabel}
        words={{ title: 'offLabFinding', choose: 'offLabChoose', healthy: 'offLabNoPathogen' }} />
      <label className="block text-[13px] font-semibold text-soil-dark/80">
        {t(label === 'other' ? 'offLabWhatFound' : 'offLabNotes')}
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2}
          placeholder={label === 'other' ? t('offLabNotesHint') : undefined}
          className={`mt-1.5 w-full rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5 text-[14px] font-normal ring-1 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b] ${
            label === 'other' && !notes.trim() ? 'ring-[#b5381c]/50' : 'ring-soil-dark/10'}`} />
        <span className="mt-1 block text-[12px] font-normal text-soil-dark/65">{t('offNoteTranslated')}</span>
      </label>
      {error && <OError error={error} />}
      {demo ? <DemoOfficerNotice /> : (
        <>
          <button onClick={submit} disabled={busy || !label || (label === 'other' && !notes.trim())}
            className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-full bg-[#1d4a2c] text-[16px] font-semibold text-white shadow-[0_12px_24px_-14px_rgba(29,74,44,0.8)] hover:bg-[#245a35] disabled:opacity-50 disabled:shadow-none">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            {t('offLabRecord')}
          </button>
          <button onClick={withdraw} disabled={busy}
            className="min-h-[44px] w-full rounded-full text-[14px] font-medium text-soil-dark/75 hover:bg-soil-dark/5 disabled:opacity-50">
            {t('offLabNoneComing')}
          </button>
        </>
      )}
    </Card>
  )
}

/** Referral options straight from the ICAR technology repository: what to
 *  recommend beyond our ladder, and which institute to route the farmer or the
 *  extension office to. */
function IcarReferral({ b }: { b: CaseBundle }) {
  const { t } = useOT()
  const names = Object.fromEntries(b.candidate_labels.map((c) => [c.id, c.name]))
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="text-[17px] font-semibold">{t('offIcarTitle')}</h2>
      <p className="mt-1 text-[13px] text-soil-dark/70">{t('offIcarSub')}</p>
      <ul className="mt-4 grid gap-3 md:grid-cols-2">
        {b.icar_referral.map((x) => (
          <li key={x.id} className="rounded-2xl bg-[#f8f6f0] p-4 text-[14px]">
            <div className="flex flex-wrap gap-1">
              <Pill tone="leaf">{t(`offIcar_${x.type}`)}</Pill>
              <Pill>{x.for_target ? t('offIcarFor', { name: names[x.for_target] ?? x.for_target }) : t('offIcarCropLevel', { crop: b.farm.crop_name })}</Pill>
            </div>
            <p className="mt-2 font-semibold leading-snug">{x.source_name}</p>
            <p className="mt-1 text-[13px] text-soil-dark/70 leading-snug">{x.summary}</p>
            {x.claim && <p className="mt-1 text-[13px] text-leaf-deep">{x.claim}</p>}
            {x.lead_time_days && <p className="mt-1 text-[13px] text-[#8a5a17]">{t('offIcarNotice', { n: x.lead_time_days })}</p>}
            <p className="mt-1.5 text-[13px] text-soil-dark/70">
              {x.institute.name}, {x.institute.city} · <a className="text-leaf-deep" href={`tel:${dialable(x.institute.phone ?? '')}`}>{x.institute.phone}</a>
              {x.institute.email && <> · <span title={x.institute.email_note}>{x.institute.email}{x.institute.email_note ? ` ${t('offUnverified')}` : ''}</span></>}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  )
}
