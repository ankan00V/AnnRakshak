// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle, ArrowLeft, ArrowRightLeft, Camera, CheckCircle2, Clock, Eye, FlaskConical, HelpCircle, Images, Loader2, PhoneCall, Plus, RefreshCw, ShieldQuestion, UserRound,
} from 'lucide-react'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import { ApiError, api } from '../../api/client'
import type { CaseBrief, ClarifyResult, DiagnoseResult, DoubtAnswer, Farm, Lang, TargetView } from '../../api/types'
import { Chips } from '../../auth/parts'
import { useAsync } from '../../lib/hooks'
import { ConfidenceMeter, GradCamOverlay, ListenButton } from '../../ui/kit'
import AdvisoryView from '../components/AdvisoryView'
import CloserLook from '../components/CloserLook'
import DemoNotice from '../components/DemoNotice'
import { AnswerByTile } from '../components/AnswerBy'
import { ProblemDetailSkeleton } from '../components/Skeletons'
import { useFarmer } from '../FarmerContext'
import { dateLocale } from '../../lib/i18n'
import { FIELD, LABEL, PANEL, PRIMARY, SECONDARY } from '../tokens'
import { FarmerError, PanelHead } from '../ui'
import { isFutureDay, isoDay } from '../../lib/dates'
import { newId } from '../../lib/outbox'

/** A photo check's result. The address carries the problem's id
 *  (/app/result/42), so a reload — or Android throwing the tab away while the
 *  farmer took a call — brings the same advice back from the server instead
 *  of an empty screen telling them nothing was found. */
export default function Result() {
  const { result } = useFarmer()
  const { id } = useParams()
  const wanted = id === undefined ? null : Number(id)
  if (result && (wanted === null || result.problem_id === wanted)) return <ResultView r={result} />
  // No id and nothing in hand: the checks this field has had are in History.
  if (wanted === null) return <Navigate to="/app/history" replace />
  return <ResultFetch id={wanted} />
}

function ResultFetch({ id }: { id: number }) {
  const { lang, setResult } = useFarmer()
  const r = useAsync(() => api.problemResult(id, lang), [id, lang], ['result', id, lang].join(':'))
  useEffect(() => {
    if (r.data) setResult(r.data)
  }, [r.data, setResult])
  if (r.error && !r.data) return <FarmerError error={r.error} onRetry={r.reload} />
  return <ProblemDetailSkeleton />
}

function ResultView({ r }: { r: DiagnoseResult }) {
  const { t, lang, farmId, setResult } = useFarmer()
  const navigate = useNavigate()
  const outcome = r.gate.outcome
  const top = r.gate.alternatives[0]
  const [escalating, setEscalating] = useState(false)
  const [askFailed, setAskFailed] = useState<Error | null>(null)
  // A sample photo checked on a shared demo field. The model and the gate are
  // real; nothing was saved, so nothing here may act as if it had been: no
  // expert asked, no follow-up, no spray check against the field.
  const example = r.example

  // Language switched on this screen: the same result, re-rendered in the new
  // language. An example is not stored anywhere, so it is checked again, and
  // so is any Doubt Doctor answer given on it.
  const langSeen = useRef(lang)
  useEffect(() => {
    if (langSeen.current === lang) return
    langSeen.current = lang
    let on = true
    const fresh = example
      ? exampleIn(farmId!, example.url, r.answered, lang)
      : r.problem_id != null ? api.problemResult(r.problem_id, lang) : null
    fresh?.then((f) => on && setResult({ ...r, ...f })).catch(() => undefined)
    return () => {
      on = false
    }
  }, [lang, r, example, farmId, setResult])

  const askExpert = async () => {
    if (r.problem_id == null) return
    setEscalating(true)
    setAskFailed(null)
    try {
      const out = await api.escalate(r.problem_id, lang)
      setResult({ ...r, gate: { ...r.gate, outcome: 'escalate', reason: 'FARMER_REQUEST' }, case: out.case, advisory: undefined, message: out.message })
    } catch (e) {
      // Silence here reads as "sent": the farmer waits for an expert who was
      // never asked. They are told, and the button is still there.
      setAskFailed(e as Error)
    } finally {
      setEscalating(false)
    }
  }

  const advise = outcome === 'advise'
  // Unfamiliar as a whole, but one part looks like the photos the model knows:
  // marked, with a prompt to photograph it. Only while it is still waiting on
  // the expert; once they have answered, the answer is what matters.
  const closer = outcome === 'escalate' && r.gate.reason === 'UNFAMILIAR_PHOTO' && r.case?.status !== 'resolved'
    ? r.heatmap?.closer_region : undefined
  return (
    <div className="space-y-5">
      <button onClick={() => navigate(example ? '/app/scan' : '/app')} className="inline-flex min-h-[44px] items-center gap-1.5 text-[15px] font-medium text-leaf-deep">
        <ArrowLeft className="h-5 w-5" aria-hidden />
        {t('back')}
      </button>

      {example && <ExampleBanner source={example.source_name} name={example.true_name} />}

      {/* The photo and what it is on the left; what to do about it, which is
          the long part, beside it. */}
      <div className="grid gap-6 lg:grid-cols-[380px_minmax(0,1fr)] xl:grid-cols-[420px_minmax(0,1fr)]">
        <div className="min-w-0 space-y-6">
          <section className={`${PANEL} p-2`}>
            {/* Square: the heatmap is drawn over the whole frame and must sit on
                the same pixels the model looked at. */}
            <div className="relative aspect-square overflow-hidden rounded-[22px] bg-leaf-deep">
              {r.image_url && <img src={r.image_url} alt="" className="h-full w-full object-cover" />}
              {r.heatmap && outcome !== 'retake' && <GradCamOverlay heatmap={r.heatmap} />}
              {closer && (
                <span
                  aria-hidden
                  className="absolute rounded-xl border-[3px] border-dashed border-white shadow-[0_0_0_9999px_rgba(0,0,0,0.25)]"
                  style={{
                    left: `${closer[0] * 100}%`, top: `${closer[1] * 100}%`,
                    width: `${(closer[2] - closer[0]) * 100}%`, height: `${(closer[3] - closer[1]) * 100}%`,
                  }}
                />
              )}
              {r.heatmap && outcome !== 'retake' && (
                <span className="absolute bottom-3 left-3 rounded-full bg-black/60 px-3 py-1 text-[13px] text-white">
                  {t('aiLookedHere')}
                </span>
              )}
              {/* The honesty line, so it has to be read in sunlight: dark on
                  ochre (5.4:1). White on ochre was 3:1. */}
              {r.is_stub && (
                <span className="absolute inset-x-3 top-3 rounded-2xl bg-ochre px-3 py-2 text-[14px] font-semibold text-soil-dark shadow">
                  {t('demoModel')}
                </span>
              )}
            </div>
            {advise && r.healthy_note && (
              <div className="mx-1 mb-1 mt-3 rounded-[20px] bg-[#f1f6ec] p-4">
                <h1 className="flex items-center gap-2 font-instrument-serif text-[30px] leading-tight text-leaf-deep">
                  <CheckCircle2 className="h-7 w-7 shrink-0" aria-hidden />
                  {t('healthyTitle')}
                </h1>
                <p className="mt-1 text-[15px]">{r.healthy_note}</p>
              </div>
            )}
            {advise && r.advisory && (
              <Diagnosis name={r.advisory.name} signature={r.advisory.signature} confidence={top.confidence ?? r.gate.confidence} r={r} />
            )}
          </section>

          {example ? <ExampleActions /> : advise && r.advisory && (
            <section className={`${PANEL} space-y-3 p-5`}>
              {r.followup && (
                <p className="flex items-center gap-2 rounded-[18px] bg-[#f5f7f1] p-3.5 text-[14px] text-soil-dark/85">
                  <Clock className="h-5 w-5 shrink-0 text-leaf-deep" aria-hidden />
                  {t('followupScheduled')} {new Date(r.followup.due_on).toLocaleDateString(dateLocale(lang), { day: 'numeric', month: 'long' })}
                </p>
              )}
              <Link to="/app/spray" className={PRIMARY}>
                <FlaskConical className="h-5 w-5" aria-hidden />
                {t('checkBottle')}
              </Link>
              <button onClick={askExpert} disabled={escalating} className={`${SECONDARY} w-full`}>
                {escalating ? <Loader2 className="h-5 w-5 animate-spin" /> : <UserRound className="h-5 w-5" aria-hidden />}
                {t('askExpert')}
              </button>
              {askFailed && <FarmerError error={askFailed} onRetry={() => { void askExpert() }} />}
            </section>
          )}
        </div>

        <div className="min-w-0 space-y-6">
          {advise && r.advisory && <AdvisoryView advisory={r.advisory} />}

          {outcome === 'clarify' && r.clarify && <DoubtDoctor r={r} />}

          {/* Both of these act on the field: re-check the photo on another
              crop's field, photograph a part of it again. An example has
              neither a photo of this field nor a field to change. */}
          {!example && outcome === 'escalate' && r.gate.reason === 'CROP_MISMATCH' && top && (top.confidence ?? 0) >= 0.6 && <CropMismatch r={r} top={top} />}

          {!example && closer && <CloserLook imageUrl={r.image_url} region={closer} />}

          {outcome === 'escalate' && <Escalated message={r.message} kase={r.case} alternatives={r.gate.alternatives} example={!!example} />}

          {outcome === 'retake' && (
            <section className={`${PANEL} p-6 text-center lg:p-8`}>
              <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-[#fbf0dc] text-[#8a5a17]">
                <RefreshCw className="h-7 w-7" aria-hidden />
              </span>
              <h1 className="mt-3 font-instrument-serif text-[30px] leading-tight">{t('retakeTitle')}</h1>
              <p className="mx-auto mt-2 max-w-md text-[15px] text-soil-dark/85">{r.message}</p>
              <p className="mx-auto mt-3 max-w-md rounded-[18px] bg-[#f5f7f1] p-3.5 text-[14px] text-soil-dark/80">{t('retakeTips')}</p>
              <Link to="/app/scan" className={`${PRIMARY.replace('w-full', 'w-auto')} mx-auto mt-5 inline-flex px-7`}>
                <Camera className="h-5 w-5" aria-hidden />
                {t('tryAgain')}
              </Link>
            </section>
          )}
        </div>
      </div>
    </div>
  )
}

/** Says, above everything else, that this is an example: which photo set it
 *  came from, what that set says it shows, and that nothing was kept. A
 *  visitor (or a judge) must never take it for a field's own record. */
function ExampleBanner({ source, name }: { source: string; name: string }) {
  const { t } = useFarmer()
  return (
    <div role="note" className="flex items-start gap-3 rounded-[20px] bg-[#fbf0dc] p-4 ring-1 ring-ochre/30">
      <Eye className="mt-0.5 h-6 w-6 shrink-0 text-[#8a5a17]" aria-hidden />
      <div>
        <p className="text-[16px] font-semibold text-[#7a4f12]">{t('exampleBanner')}</p>
        <p className="mt-0.5 text-[15px] text-soil-dark/80">
          {t('exampleLabelled').replace('{name}', name).replace('{source}', source)}
        </p>
      </div>
    </div>
  )
}

/** What a visitor can do next from an example: look at another, or register a
 *  field of their own, where the same check is saved and acted on. */
function ExampleActions() {
  const { t } = useFarmer()
  return (
    <div className="space-y-4">
      <Link to="/app/scan" className={PRIMARY}>
        <Images className="h-5 w-5" aria-hidden />
        {t('exampleAnother')}
      </Link>
      <DemoNotice body={t('demoSamplesBody')} />
    </div>
  )
}

function Diagnosis({ name, signature, confidence, r }: { name: string; signature: string; confidence: number; r: DiagnoseResult }) {
  const { t } = useFarmer()
  return (
    <div className="space-y-4 px-3 pb-4 pt-4">
      <div>
        <h1 className="font-instrument-serif text-[34px] leading-tight text-balance lg:text-[38px]">{name}</h1>
        <p className="mt-1 text-[15px] leading-snug text-soil-dark/80">{signature}</p>
      </div>
      {r.answered ? (
        <div className="rounded-[18px] bg-[#fbf0dc] p-3.5">
          <p className="flex items-center gap-1.5 text-[14px] font-semibold text-[#7a4f12]">
            <HelpCircle className="h-4 w-4" aria-hidden />
            {t('advisedByDoubt')}
          </p>
          <p className="mt-1 text-[14px] text-soil-dark/85">"{r.answered.question}" → <b>{t(r.answered.answer === 'yes' ? 'yes' : 'no')}</b></p>
        </div>
      ) : (
        <ConfidenceMeter value={confidence} label={t('confidence')} askLabel={t('meterAsk')} adviseLabel={t('meterAdvise')} />
      )}
      {r.prior_bias && Object.keys(r.prior_bias).length > 0 && (
        <p className="text-[13px] text-soil-dark/70">{t('learnedNote')}</p>
      )}
      <Alternatives alts={r.gate.alternatives.slice(1)} />
    </div>
  )
}

function Alternatives({ alts }: { alts: TargetView[] }) {
  const { t } = useFarmer()
  if (alts.length === 0) return null
  return (
    <div>
      <p className="text-[14px] font-semibold text-soil-dark/80">{t('otherPossibilities')}</p>
      <ul className="mt-2 space-y-2">
        {alts.map((a) => (
          <li key={a.id} className="flex items-center gap-3 text-[14px]">
            <span className="min-w-0 flex-1 leading-snug">{a.name}</span>
            <span className="h-2 w-24 overflow-hidden rounded-full bg-soil-dark/[0.08]">
              <span className="block h-full rounded-full bg-[#4b8b3b]/50" style={{ width: `${Math.round((a.confidence ?? 0) * 100)}%` }} />
            </span>
            <span className="w-10 text-right tabular-nums text-soil-dark/75">{Math.round((a.confidence ?? 0) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** The model is torn between two labels: show both, ask one physical question
 *  authored in the knowledge base. "Can't tell" escalates — never a coin flip. */
function DoubtDoctor({ r }: { r: DiagnoseResult }) {
  const { t, lang, farmId, setResult } = useFarmer()
  const [busy, setBusy] = useState<string | null>(null)
  const [failed, setFailed] = useState<Error | null>(null)
  const c = r.clarify!

  const answer = async (a: 'yes' | 'no' | 'unknown') => {
    setBusy(a)
    setFailed(null)
    try {
      // An example has no problem to record the answer on: the same rule is
      // applied and the outcome shown, and nothing is written.
      const out = r.example || r.problem_id == null
        ? await api.exampleAnswer(farmId!, c.cue_id, a, lang)
        : await api.clarify(r.problem_id, c.cue_id, a, lang)
      setResult(afterAnswer(r, out, { cue_id: c.cue_id, question: c.question, answer: a }))
    } catch (e) {
      // 409: this question was settled already — answered on another screen,
      // or sent to an expert since. Show the result as it stands rather than
      // an error beside a question the server will not take again.
      if (e instanceof ApiError && e.status === 409 && !r.example && r.problem_id != null) {
        const fresh = await api.problemResult(r.problem_id, lang).catch(() => null)
        if (fresh) {
          setResult({ ...r, ...fresh, clarify: fresh.clarify })
          return
        }
      }
      // The farmer looked at their crop and answered. Losing that without a
      // word leaves the question on screen as though they never did.
      setFailed(e as Error)
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="space-y-6">
      <div className={`${PANEL} p-5 lg:p-6`}>
        <PanelHead icon={ShieldQuestion} title={t('twoPossibilities')} />
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          {c.candidates.map((cand) => {
            const conf = r.gate.alternatives.find((a) => a.id === cand.id)?.confidence ?? 0
            return (
              <div key={cand.id} className="rounded-[20px] bg-[#f5f7f1] p-4">
                <p className="flex items-baseline justify-between gap-2">
                  <span className="text-[16px] font-semibold leading-tight">{cand.name}</span>
                  <span className="shrink-0 text-[14px] tabular-nums text-soil-dark/70">{Math.round(conf * 100)}%</span>
                </p>
                <p className="mt-2 text-[14px] leading-snug text-soil-dark/80">{cand.signature}</p>
              </div>
            )
          })}
        </div>
      </div>

      <div className="rounded-[28px] bg-[#1d4a2c] p-5 text-white lg:p-6">
        <div className="flex items-start justify-between gap-3">
          <p className="flex items-center gap-2 text-[15px] font-semibold text-white/85">
            <HelpCircle className="h-5 w-5 shrink-0" aria-hidden />
            {t('oneQuestion')}
          </p>
          <ListenButton text={c.question} lang={lang} label={t('listen')} stopLabel={t('stop')} compact tone="light" />
        </div>
        <p className="mt-3 text-[21px] font-medium leading-snug">{c.question}</p>
        <div className="mt-5 flex gap-2">
          {([['yes', t('yes'), 'bg-white text-[#1d4a2c]'], ['no', t('no'), 'bg-white text-[#1d4a2c]'], ['unknown', t('cantTell'), 'bg-white/10 text-white ring-1 ring-white/30']] as const).map(([a, label, cls]) => (
            <button key={a} onClick={() => answer(a)} disabled={busy !== null} className={`min-h-[56px] flex-[1_0_auto] rounded-2xl px-2 text-[15px] font-semibold leading-tight ${cls}`}>
              {busy === a ? <Loader2 className="mx-auto h-5 w-5 animate-spin" /> : label}
            </button>
          ))}
        </div>
        {/* On this card's own dark ground, not an ErrorBox: the buttons are
            still live, so saying what happened is the whole fix. */}
        {failed && (
          <p role="alert" className="mt-3 flex items-start gap-2 text-[15px] text-white/90">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-ochre" aria-hidden />
            {t('notSaved')}
          </p>
        )}
      </div>
    </section>
  )
}

/** The result once the farmer has answered the Doubt Doctor: the advice the
 *  answer settled on, or the expert it sends the photo to. The answer is kept
 *  on the result either way, so the screen can say what decided it and, for an
 *  example, give it again in another language. */
function afterAnswer(r: DiagnoseResult, out: ClarifyResult, answered: DoubtAnswer): DiagnoseResult {
  if (out.outcome === 'advise' && out.advisory) {
    const resolved = r.gate.alternatives.find((x) => x.id === out.resolved_target) ?? r.gate.alternatives[0]
    return {
      ...r,
      gate: { ...r.gate, outcome: 'advise', alternatives: [resolved, ...r.gate.alternatives.filter((x) => x.id !== resolved.id)] },
      advisory: out.advisory,
      followup: out.followup,
      clarify: undefined,
      answered,
    }
  }
  return { ...r, gate: { ...r.gate, outcome: 'escalate' }, case: out.case, message: out.message ?? '', clarify: undefined, answered }
}

/** An example in another language. It is saved nowhere, so it is checked
 *  again; and if the farmer had answered the Doubt Doctor on it, the same
 *  answer is given again, or the switch would put the question back and take
 *  away the advice their answer earned. */
async function exampleIn(farmId: number, url: string, answered: DoubtAnswer | undefined, lang: Lang): Promise<DiagnoseResult> {
  const fresh = await api.example(farmId, url, lang)
  if (!answered) return fresh
  const cue = fresh.gate.outcome === 'clarify' ? fresh.clarify : undefined
  // The same photo through the same model asks the same question. If it did
  // not (a model shipped in between), the old answer is to a question no
  // longer asked: show the fresh result, unanswered.
  if (!cue || cue.cue_id !== answered.cue_id) return { ...fresh, answered: undefined }
  const out = await api.exampleAnswer(farmId, answered.cue_id, answered.answer, lang)
  return afterAnswer(fresh, out, { ...answered, question: cue.question })
}

function Escalated({ message, kase, alternatives, example = false }: {
  message: string; kase?: CaseBrief; alternatives: TargetView[]; example?: boolean
}) {
  const { t } = useFarmer()
  return (
    <section className="space-y-6">
      <div className={`${PANEL} p-5 lg:p-6`}>
        <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-sky-100 text-sky-800">
          <UserRound className="h-7 w-7" aria-hidden />
        </span>
        {/* An example was sent nowhere: say what would happen on a real field,
            not that it happened. */}
        <h1 className="mt-3 font-instrument-serif text-[30px] leading-tight">{example ? t('exampleEscalateTitle') : t('sentToExpert')}</h1>
        <p className="mt-2 text-[15px] leading-relaxed text-soil-dark/85">{message}</p>
        {!example && <p className="mt-3 rounded-[18px] bg-[#fdf0ed] p-3.5 text-[15px] font-medium text-[#9a2f17]">{t('sentToExpertSub')}</p>}
        {kase && kase.status === 'open' && (
          <div className="mt-4 grid grid-cols-2 gap-3">
            <div className="rounded-[20px] bg-[#f5f7f1] p-4">
              <p className="text-[13px] text-soil-dark/75">{t('queuePosition')}</p>
              <p className="mt-1 text-[26px] font-semibold tabular-nums">{kase.queue_position}</p>
            </div>
            <AnswerByTile kase={kase} />
          </div>
        )}
        {!example && (
          <a href="tel:18001801551" className={`${SECONDARY} mt-4 w-full`}>
            <PhoneCall className="h-5 w-5" aria-hidden />
            {t('callKcc')}
          </a>
        )}
        {kase && <p className="mt-3 text-center text-[13px] text-soil-dark/75">{t('caseNumber').replace('{n}', String(kase.id))}</p>}
      </div>
      {alternatives.length > 0 && (
        <div className={`${PANEL} p-5`}>
          <Alternatives alts={alternatives} />
        </div>
      )}
    </section>
  )
}

/** The photo shows another crop than the farm is registered for. Say what the
 *  model sees, and let the farmer re-check the same photo on a farm of that crop. */
function CropMismatch({ r, top }: { r: DiagnoseResult; top: TargetView }) {
  const { t, lang, farmId, setFarmId, setResult } = useFarmer()
  const navigate = useNavigate()
  const farms = useAsync(() => api.farms(lang), [lang], ['farms', lang].join(':'))
  const crops = useAsync(() => api.crops(lang), [lang], ['crops', lang].join(':'))
  const [busy, setBusy] = useState<number | null>(null)
  const [err, setErr] = useState<Error | null>(null)
  const info = crops.data?.find((c) => c.id === top.crop)
  const cropName = info?.name ?? top.crop
  const others: Farm[] = (farms.data ?? []).filter((f) => f.crop === top.crop).slice(0, 4)
  const mine = (farms.data ?? []).find((x) => x.id === farmId) ?? farms.data?.[0]
  const [adding, setAdding] = useState(false)
  // Empty until the farmer says: a date filled in for them is a guess the
  // stage and every warning keyed to it would be built on.
  const [sowing, setSowing] = useState('')
  // Rice is planted out about three weeks after its nursery is sown, and the
  // two dates give stages three weeks apart: asked, as the field form asks.
  const [basis, setBasis] = useState<'' | 'sown' | 'transplanted'>('')
  const nursery = !!info?.nursery_days
  const [area, setArea] = useState('1')
  const areaOk = parseFloat(area) > 0 && parseFloat(area) <= 1000
  // One name per field for this photo, and the field made here kept: a request
  // that timed out after the server saved it, tried again, made a second
  // problem and a second field.
  const refs = useRef(new Map<number, string>())
  const made = useRef<Farm | null>(null)
  const ready = areaOk && !!sowing && !isFutureDay(sowing) && (!nursery || !!basis)

  /** The farmer grows this crop too, on another plot: register it from here,
   *  copying the place, watering and language from the field they are
   *  standing in, and check the same photo on it straight away. */
  const addAndCheck = async () => {
    if (!mine || !r.image_url) return
    setBusy(-1)
    setErr(null)
    try {
      const farm = made.current ?? await api.createFarm({
        farmer_name: mine.farmer_name, lang: mine.lang, crop: top.crop, sowing_date: sowing,
        date_basis: nursery ? basis : 'sown',
        state: mine.state ?? null, district: mine.district, village: mine.village, lat: mine.lat, lon: mine.lon,
        irrigation: mine.irrigation ?? null, area_acres: parseFloat(area),
      })
      made.current = farm
      await recheck(farm)
    } catch (e) {
      setErr(e as Error)
      setBusy(null)
    }
  }

  const recheck = async (f: Farm) => {
    if (!r.image_url) return
    setBusy(f.id)
    setErr(null)
    try {
      const blob = await (await fetch(r.image_url)).blob()
      const ref = refs.current.get(f.id) ?? newId()
      refs.current.set(f.id, ref)
      const out = await api.diagnose(f.id, blob, f.lang, undefined, ref)  // that farm's own language: the app switches to it
      setFarmId(f.id)
      setResult(out)
      navigate(`/app/result/${out.problem_id}`)
    } catch (e) {
      setErr(e as Error)
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="rounded-[28px] bg-[#fbf0dc] p-5 ring-1 ring-ochre/25 lg:p-6">
      <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#f6e2bb] text-[#8a5a17]">
        <ArrowRightLeft className="h-7 w-7" aria-hidden />
      </span>
      <h1 className="mt-3 font-instrument-serif text-[30px] leading-tight">{t('mismatchTitle').replace('{crop}', cropName)}</h1>
      <p className="mt-2 text-[15px] leading-relaxed text-soil-dark/85">
        {t('mismatchBody').replace('{name}', top.name).replace('{crop}', cropName)
          .replace('{pct}', String(Math.round((top.confidence ?? 0) * 100)))}
      </p>
      {others.length > 0 && (
        <>
          <p className="mt-4 text-[15px] font-semibold">{t('mismatchPick').replace('{crop}', cropName)}</p>
          <div className="mt-2 grid gap-2">
            {others.map((f) => (
              <button key={f.id} onClick={() => recheck(f)} disabled={busy !== null}
                className="flex min-h-[52px] items-center justify-between gap-2 rounded-2xl bg-white px-4 text-left text-[15px] ring-1 ring-soil-dark/10 disabled:opacity-60">
                <span><span className="font-semibold">{f.farmer_name}</span> <span className="text-[13px] text-soil-dark/70">· {f.district}</span></span>
                {busy === f.id ? <Loader2 className="w-4 h-4 animate-spin" /> : <span className="text-[14px] font-semibold text-leaf-deep">{t('mismatchCheck')} →</span>}
              </button>
            ))}
          </div>
        </>
      )}
      {others.length === 0 && !adding && (
        <button onClick={() => setAdding(true)}
          className={`${PRIMARY} mt-4`}>
          <Plus className="w-4 h-4" />
          {t('mismatchAddField').replace('{crop}', cropName)}
        </button>
      )}
      {adding && (
        <div className="mt-4 space-y-4 rounded-[20px] bg-white p-4">
          <p className="text-[16px] font-semibold">{t('mismatchNewField').replace('{crop}', cropName)}</p>
          {nursery && (
            <div className={LABEL}>
              <p className="mb-1.5">{t('dateBasisAsk')}</p>
              <Chips columns={2} value={basis ? [basis] : []} onChange={([v]) => setBasis(v)}
                options={[{ id: 'sown' as const, label: t('dateBasisSown') },
                          { id: 'transplanted' as const, label: t('dateBasisTransplanted') }]} />
            </div>
          )}
          <label className={LABEL}>
            {nursery ? (basis === 'transplanted' ? t('transplantDate') : t('sowingDateOnly')) : t('sowingDate')}
            <input type="date" value={sowing} max={isoDay()} required
              onChange={(e) => setSowing(e.target.value)}
              className={FIELD} />
          </label>
          <label className={LABEL}>
            {t('area')}
            <input type="number" inputMode="decimal" min="0.1" max="1000" step="0.1" value={area}
              onChange={(e) => setArea(e.target.value)}
              className={FIELD} />
          </label>
          <button onClick={addAndCheck} disabled={busy !== null || !ready}
            className={PRIMARY}>
            {busy !== null ? <Loader2 className="w-4 h-4 animate-spin" /> : <Camera className="w-4 h-4" />}
            {t('mismatchAddAndCheck')}
          </button>
        </div>
      )}
      {err && <div className="mt-3"><FarmerError error={err} /></div>}
    </section>
  )
}
