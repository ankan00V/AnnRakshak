// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { ArrowLeft, Camera, Clock, FlaskConical, History as HistoryIcon, Loader2, Phone, UserCheck, UserRound } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import type { LabReferral } from '../../api/types'
import { api } from '../../api/client'
import type { ProblemView } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { dateLocale } from '../../lib/i18n'
import { serverTime } from '../../lib/dates'
import { HistorySkeleton, ProblemDetailSkeleton } from '../components/Skeletons'
import AdvisoryView from '../components/AdvisoryView'
import CloserLook from '../components/CloserLook'
import { AnswerByTile } from '../components/AnswerBy'
import QuestionCard from '../components/QuestionCard'
import { useReadOnlyFarm } from '../components/DemoNotice'
import LastKnown from '../components/LastKnown'
import ProblemRow, { problemStatus } from '../components/ProblemRow'
import { useFarmer } from '../FarmerContext'
import { useHome } from '../useHome'
import { PANEL, SECONDARY, STATUS_PILL } from '../tokens'
import { FarmerError, PanelHead, PhotoCurve } from '../ui'

/** Every photo check on this field, newest first. */
export default function History() {
  const { t } = useFarmer()
  const home = useHome()
  if (home.loading && !home.data) return <HistorySkeleton />
  if (home.error && !home.data) return <FarmerError error={home.error} onRetry={home.reload} />
  const problems = home.data!.problems.filter((p) => p.gate_outcome !== 'retake')
  return (
    <section className={`${PANEL} p-5 lg:p-6`}>
      <PanelHead icon={HistoryIcon} title={t('historyListTitle').replace('{n}', String(problems.length))}
        sub={home.data!.farm.crop_name} />
      {problems.length === 0 ? (
        <div className="mt-5 flex flex-col items-start gap-4 rounded-[20px] bg-[#f5f7f1] p-5 sm:flex-row sm:items-center">
          <p className="flex-1 text-[15px] text-soil-dark/80">{t('noProblems')}</p>
          <Link to="/app/scan"
            className="flex min-h-[48px] items-center gap-2 rounded-full bg-[#2f6a39] px-5 text-[15px] font-semibold text-white hover:bg-[#2a5f33]">
            <Camera className="h-5 w-5" aria-hidden /> {t('qaScan')}
          </Link>
        </div>
      ) : (
        <ul className="mt-5 grid gap-3 md:grid-cols-2">
          {problems.map((p) => <li key={p.id}><ProblemRow p={p} /></li>)}
        </ul>
      )}
    </section>
  )
}

/** Where the sample goes, and what to put in the bag.
 *
 *  A farmer who is told "sent to a laboratory" and nothing else cannot act on
 *  it. So the card carries the one thing they have to do — ring this number,
 *  take it to this address, packed this way — with the telephone as a button
 *  big enough for a thumb in the field, and the steps on the screen rather
 *  than behind a tap. The case number is what ties the clinic's answer to this
 *  field, and a step below tells them to pack it, so it is as large as the
 *  place. */
function LabCard({ r, caseId }: { r: LabReferral; caseId: number | null }) {
  const { t } = useFarmer()
  const lab = r.lab
  const done = r.status === 'result_recorded'
  const phone = lab?.phone ?? lab?.university?.phone ?? null
  return (
    <section className={`${PANEL} p-5`}>
      <PanelHead icon={FlaskConical} title={done ? t('labResultTitle') : t('labTitle')}
        sub={done ? undefined : t('labWaiting')} />
      {done ? (
        <div className="mt-4 rounded-[20px] bg-[#f1f6ec] p-4">
          <p className="text-[20px] font-semibold leading-tight">{r.result_name ?? r.result_label}</p>
          {r.result_notes && <p className="mt-2 text-[15px] leading-relaxed text-soil-dark/85">{r.result_notes}</p>}
          {lab && <p className="mt-2 text-[14px] text-soil-dark/70">{lab.name}</p>}
        </div>
      ) : lab && (
        <>
          <div className="mt-4 rounded-[20px] bg-[#f5f7f1] p-4">
            <p className="text-[19px] font-semibold leading-tight">{lab.name}</p>
            {lab.address ? <p className="mt-1 text-[15px] leading-relaxed text-soil-dark/80">{lab.address}</p> : (
              <>
                <p className="mt-1 text-[15px] leading-relaxed text-soil-dark/80">{t('district')}: {lab.district}</p>
                <p className="mt-1 text-[15px] font-medium leading-relaxed">{t('labNoAddress')}</p>
              </>
            )}
            {phone && (
              <a href={`tel:${phone.replace(/[^0-9+]/g, '')}`}
                className="mt-3 flex min-h-[52px] items-center justify-center gap-2 rounded-full bg-[#2f6a39] px-5 text-[17px] font-semibold text-white">
                <Phone className="h-5 w-5" aria-hidden /> {t('labCall')} {phone}
              </a>
            )}
            {!lab.phone && lab.university?.phone && (
              <p className="mt-2 text-center text-[13px] text-soil-dark/70">{t('labRingUniversity')}</p>
            )}
          </div>
          {caseId !== null && (
            <p className="mt-3 rounded-[20px] bg-[#fdf5e6] p-4 text-center text-[22px] font-semibold tabular-nums text-[#7a4f12]">
              {t('caseNumber').replace('{n}', String(caseId))}
            </p>
          )}
          {r.sampling_steps.length > 0 && (
            <>
              <h3 className="mt-5 text-[17px] font-semibold">{t('labHowTo')}</h3>
              <ol className="mt-2 space-y-2.5">
                {r.sampling_steps.map((step, i) => (
                  <li key={i} className="flex gap-3 text-[15px] leading-relaxed">
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#e3efd9] text-[14px] font-semibold text-[#2f6a39] tabular-nums">{i + 1}</span>
                    <span className="min-w-0 flex-1">{step}</span>
                  </li>
                ))}
              </ol>
            </>
          )}
          <p className="mt-4 text-[13px] text-soil-dark/65">{t('labSentBy').replace('{name}', r.referred_by)}</p>
        </>
      )}
    </section>
  )
}

/** One photo check: the photo, what it is, who has looked at it, and the
 *  advice that goes with it. */
export function ProblemDetail() {
  const { id } = useParams()
  const { lang, t } = useFarmer()
  // Kept on the phone like every other screen: a diagnosis the farmer already
  // received must still open when they are back in the field without signal.
  const p = useAsync(() => api.problem(Number(id), lang), [id, lang], ['problem', id, lang].join(':'))
  // The officer sees that it has been opened, and rings the farmers who have
  // not. Told once the page is up; offline it is simply told another time.
  const readOnly = useReadOnlyFarm() !== null
  const shown = p.data?.id
  useEffect(() => {
    if (shown !== undefined && !readOnly && navigator.onLine) void api.problemSeen(shown).catch(() => undefined)
  }, [shown, readOnly])
  if (p.loading && !p.data) return <ProblemDetailSkeleton />
  if (p.error && !p.data) return <FarmerError error={p.error} onRetry={p.reload} />
  const d = p.data!
  const s = problemStatus(d, t)
  const Icon = s.icon
  const date = d.opened_at
    ? serverTime(d.opened_at).toLocaleDateString(dateLocale(lang), { day: 'numeric', month: 'long', year: 'numeric' })
    : null
  return (
    <div className="space-y-5">
      {p.error && <LastKnown at={p.savedAt} onRetry={p.reload} />}
      <Link to="/app/history" className="inline-flex min-h-[44px] items-center gap-1.5 text-[15px] font-medium text-leaf-deep">
        <ArrowLeft className="h-5 w-5" aria-hidden /> {t('historyTitle')}
      </Link>
      {(d.questions ?? []).map((q) => <QuestionCard key={q.id} q={q} onDone={p.reload} />)}
      {/* The photo and who has looked at it beside the advice, which is the
          long part: neither column is left empty whatever the case holds. */}
      <div className="grid gap-6 lg:grid-cols-[380px_minmax(0,1fr)] xl:grid-cols-[420px_minmax(0,1fr)]">
        <div className="min-w-0 space-y-6">
          <section className={`${PANEL} p-2`}>
            {d.image_url && (
              <div className="relative overflow-hidden rounded-[22px] bg-[#eef3e6]">
                <img src={d.image_url} alt="" className="aspect-[4/3] w-full object-cover sm:aspect-[16/10] lg:aspect-[4/3]" />
                <PhotoCurve />
              </div>
            )}
            <div className="px-3 pb-4 pt-2 sm:px-4">
              <h1 className="font-instrument-serif text-[34px] leading-tight text-balance lg:text-[40px]">{d.name ?? t('problemUnnamed')}</h1>
              <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[14px] font-medium ${STATUS_PILL[s.tone]}`}>
                  <Icon className="h-4 w-4" aria-hidden /> {s.label}
                </span>
                {date && <span className="text-[14px] text-soil-dark/70">{date}</span>}
              </p>
            </div>
          </section>
          {/* Once a laboratory has overruled the officer, the card below is
              the verdict; this one would credit the officer with it. */}
          {d.expert && !d.expert.by_laboratory && (
            <section className={`${PANEL} p-5`}>
              <PanelHead icon={UserCheck} title={t('expertVerdict')} sub={d.expert.expert_name} />
              {/* The expert could not read the photo: how to take a better one, and the camera, right here. */}
              {d.expert.final_label === 'new_photo' && (
                <div className="mt-4 space-y-3">
                  <p className="rounded-[20px] bg-[#f5f7f1] p-4 text-[15px] leading-relaxed text-soil-dark/85">{t('retakeTips')}</p>
                  <Link to="/app/scan"
                    className="flex min-h-[52px] items-center justify-center gap-2 rounded-full bg-[#2f6a39] px-5 text-[16px] font-semibold text-white hover:bg-[#2a5f33]">
                    <Camera className="h-5 w-5" aria-hidden /> {t('scanRetake')}
                  </Link>
                </div>
              )}
              {d.expert.notes && <p className="mt-4 rounded-[20px] bg-[#f1f6ec] p-4 text-[15px] leading-relaxed">{d.expert.notes}</p>}
              {d.expert.referred_to_lab && !d.lab_referral && (
                <p className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-sky-100 px-3 py-1 text-[14px] font-medium text-sky-800">
                  <FlaskConical className="h-4 w-4" aria-hidden /> {t('sentToLab')}
                </p>
              )}
            </section>
          )}
          {/* A withdrawn sample leaves nothing to carry and nothing to wait for. */}
          {d.lab_referral && d.lab_referral.status !== 'cancelled' && <LabCard r={d.lab_referral} caseId={d.case?.id ?? null} />}
          {d.case && d.case.status === 'open' && (
            <section className={`${PANEL} p-5`}>
              <PanelHead icon={Clock} title={t('awaitingExpert')} sub={t('caseWaitSub')} />
              <dl className="mt-4 grid grid-cols-2 gap-3">
                <div className="rounded-[20px] bg-[#f5f7f1] p-4">
                  <dt className="text-[13px] text-soil-dark/75">{t('queuePosition')}</dt>
                  <dd className="mt-1 text-[26px] font-semibold tabular-nums">{d.case.queue_position}</dd>
                </div>
                <AnswerByTile kase={d.case} as="dl" />
              </dl>
            </section>
          )}
          <AskExpert p={d} onAsked={p.reload} />
        </div>
        <div className="min-w-0 space-y-6">
          {d.closer_region && d.case?.status === 'open' && <CloserLook imageUrl={d.image_url} region={d.closer_region} />}
          {d.advisory && <AdvisoryView advisory={d.advisory} />}
        </div>
      </div>
    </div>
  )
}

/** Doubt about the AI's advice usually comes later — that evening, or after
 *  a neighbour has looked — not on the result screen, which is gone by then.
 *  So the way to an expert is here too, on any open problem that so far only
 *  the AI (or the farmer's own answer to its question) has advised on. */
function AskExpert({ p, onAsked }: { p: ProblemView; onAsked: () => void }) {
  const { lang, t } = useFarmer()
  const readOnly = useReadOnlyFarm() !== null
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<Error | null>(null)
  const machineOnly = p.advisory_source === 'model' || p.advisory_source === 'doubt_doctor'
  if (readOnly || !machineOnly || p.status !== 'open' || p.expert || p.case?.status === 'open') return null
  const ask = async () => {
    setBusy(true)
    setFailed(null)
    try {
      await api.escalate(p.id, lang)
      // The problem read again shows the case waiting, with its place in the queue.
      onAsked()
    } catch (e) {
      // Silence reads as "sent": the farmer would wait for an expert who was never asked.
      setFailed(e as Error)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className={`${PANEL} space-y-3 p-5`}>
      <button onClick={ask} disabled={busy} className={`${SECONDARY} w-full`}>
        {busy ? <Loader2 className="h-5 w-5 motion-safe:animate-spin" aria-hidden /> : <UserRound className="h-5 w-5" aria-hidden />}
        {t('askExpert')}
      </button>
      <p className="text-[14px] text-soil-dark/75">{t('caseWaitSub')}</p>
      {failed && <FarmerError error={failed} onRetry={() => { void ask() }} />}
    </section>
  )
}
