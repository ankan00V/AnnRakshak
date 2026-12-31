// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import {
  AlertTriangle, ArrowRight, ArrowRightLeft, BookOpen, Bug, CalendarCheck, CalendarDays, Camera, Check, ChevronDown, ChevronRight,
  Clock, CloudRain, Droplet, Droplets, FlaskConical, Leaf, Loader2, MapPin, ShieldCheck, Sparkles, Stethoscope, Video, Wheat, Wind,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { api, ApiError } from '../../api/client'
import ReportSheet from '../components/ReportSheet'
import type { AlertView, CropInfo, Farm, Lang, ProblemView, Treated, WeatherView } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { dateLocale } from '../../lib/i18n'
import { useReadOnlyFarm } from '../components/DemoNotice'
import SeasonSwitch from '../components/SeasonSwitch'
import { fieldPhoto } from '../fieldPhoto'
import { Card } from '../../ui/kit'
import { HomeSkeleton } from '../components/Skeletons'
import LastKnown from '../components/LastKnown'
import LocationAsk from '../components/LocationAsk'
import ProblemRow from '../components/ProblemRow'
import QuestionCard from '../components/QuestionCard'
import { askKrishi } from '../../krishi/bus'
import { FarmerError, hideBroken, PanelHead, PestPhoto, PhotoCurve, SkyIcon } from '../ui'
import { PANEL, RISK, SECONDARY, wmoKey } from '../tokens'
import { TourButton } from '../tour/Tour'
import { useFarmer } from '../FarmerContext'
import { WeatherAge } from '../components/WeatherSource'
import { fieldState, type FieldState } from '../fieldState'
import { useHome } from '../useHome'

export default function Home() {
  const { farmId, lang, t } = useFarmer()
  const home = useHome()
  const crops = useAsync(() => api.crops(lang), [lang], ['crops', lang].join(':'))
  // The same request, and the same cache entry, as the weather screen's.
  const weather = useAsync(() => api.weather(farmId!, lang), [farmId, lang], ['weather', farmId!, lang].join(':'))
  // Questions answered on this screen. They leave at once; the reload that
  // confirms it runs behind them, and is not something to make a farmer watch.
  const [answered, setAnswered] = useState<number[]>([])
  // Two questions first, so the field and the quick actions stay in view; the
  // rest open here in place, never on another screen.
  const [allDue, setAllDue] = useState(false)
  // The farmer's fields, from the request and cache the field list shares:
  // with more than one, changing field is said in words, not only by a chevron.
  const farms = useAsync(() => api.farms(lang), [lang], ['farms', lang].join(':'))

  if (home.loading && !home.data) return <HomeSkeleton />
  // Only with nothing at all to show does the error become the screen. Where
  // this phone kept the last home payload the farmer gets their own field back
  // and the error is one line above it, which in a place with no signal is
  // worth more to them than a page that is empty but correct.
  if (home.error && !home.data) return <FarmerError error={home.error} onRetry={home.reload} />
  const d = home.data!
  const w = weather.data
  const lastKnown = home.error ? <LastKnown at={home.savedAt} onRetry={home.reload} /> : null
  const crop = crops.data?.find((c) => c.id === d.farm.crop)
  const openAlerts = d.alerts.filter((a) => a.outcome === null || a.outcome === 'snoozed')
  const due = d.followups_due.filter((f) => !answered.includes(f.id))
  const questions = d.questions ?? []

  // The field's own lifecycle: close the season when the crop comes off, and
  // start the next one here rather than registering the plot again.
  const season = (
    <SeasonSwitch farm={d.farm} crops={crops.data ?? null} onChange={() => home.reload()} />
  )
  const location = <LocationAsk farm={d.farm} onUpdated={(farm) => home.setData({ ...d, farm })} />

  // A harvested field gets its own screen rather than the working one with
  // the contents removed. The crop is off: there is nothing to do today, and
  // a screen that still looks like a working one invites the farmer to look
  // for something that is not there. One statement, one way forward.
  if (d.farm.status === 'fallow') {
    const cut = fieldPhoto(d.farm)
    return (
      <div className="max-w-2xl mx-auto space-y-5">
        {lastKnown}
        <Card className="overflow-hidden p-0 bg-soil-dark text-cream border-0">
          {/* A cut paddy field, straw still lying in windrows. The state this
              screen is describing, for a farmer who reads little — the picture
              says "harvested" before the sentence does. Illustration, not a
              photograph of this particular plot. */}
          <div className="relative h-[140px] md:h-[170px]">
            {cut && <img onError={hideBroken} src={cut.src} srcSet={cut.srcSet || undefined} sizes="(min-width: 768px) 672px, calc(100vw - 32px)" alt=""
              width={cut.width} height={cut.height} fetchPriority="high" decoding="async"
              className="w-full h-full object-cover" />}
            <div aria-hidden className="absolute inset-0 bg-gradient-to-t from-soil-dark via-soil-dark/45 to-soil-dark/10" />
          </div>
          <div className="relative -mt-8 p-5 md:p-7">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-ochre/20 px-2.5 py-1 text-[13px] font-semibold text-[#f2c27a]">
              <Wheat className="w-3.5 h-3.5" aria-hidden /> {t('seasonRestingShort')}
            </span>
            {/* h2: the shell's greeting is this screen's one h1. */}
            <h2 className="mt-3 font-instrument-serif text-3xl leading-tight">{t('harvestedTitle')}</h2>
            <p className="mt-2 text-sm font-light leading-relaxed text-cream/75 text-pretty">
              {t('harvestedBody').replace('{on}', d.farm.harvested_on ?? '')}
            </p>
          </div>
        </Card>
        {season}
        <Link to="/app/history" className="flex min-h-[44px] items-center justify-center text-center text-[15px] font-medium text-leaf-deep">
          {t('harvestedHistory')} →
        </Link>
      </div>
    )
  }

  const stageName = crop?.stages.find((s) => s.key === d.farm.stage)?.name ?? d.farm.stage_name
  const state = fieldState(d.problems, openAlerts)
  // One row for a disease, its newest photo; every photo is under "See all".
  const recent = d.problems.filter((p, i, all) => p.gate_outcome !== 'retake'
    && (!p.target || all.findIndex((q) => q.target === p.target && q.gate_outcome !== 'retake') === i))

  return (
    <div className="space-y-6">
      {lastKnown}
      {location}
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px] 2xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="space-y-6 min-w-0">
          <FieldCard farm={d.farm} stages={crop?.stages ?? []} state={state} several={(farms.data?.length ?? 0) > 1} />
          {/* A person is waiting on these, so they come before anything the app asks. */}
          {questions.map((q) => <QuestionCard key={`q${q.id}`} q={q} onDone={home.reload} />)}
          {due.length > 0 && (
            <section className="space-y-3">
              {(allDue ? due : due.slice(0, 2)).map((f) => (
                <FollowUp key={f.id} id={f.id} name={f.name} dueOn={f.due_on}
                  onDone={() => { setAnswered((a) => [...a, f.id]); home.reload() }} />
              ))}
              {!allDue && due.length > 2 && (
                <button onClick={() => setAllDue(true)} className={`${SECONDARY} w-full`}>
                  {t('moreFollowups').replace('{n}', String(due.length - 2))}
                </button>
              )}
            </section>
          )}
          <QuickActions />
          <div className="xl:hidden"><WeatherPanel v={w} loading={weather.loading && !w} error={weather.error} savedAt={weather.savedAt} onRetry={weather.reload} /></div>
          <FieldChecks alerts={openAlerts} stage={stageName} />
          {d.model.is_stub && (
            <p className="flex items-center gap-1.5 text-[13px] text-soil-dark/75">
              <Sparkles className="w-3.5 h-3.5" aria-hidden /> {t('demoModel')}
            </p>
          )}
        </div>
        <aside className="space-y-6 min-w-0">
          <div className="hidden xl:block"><WeatherPanel v={w} loading={weather.loading && !w} error={weather.error} savedAt={weather.savedAt} onRetry={weather.reload} /></div>
          <SeasonCard farm={d.farm} />
          <RecentProblems problems={recent} />
          {season}
          <div className="lg:hidden"><TourButton variant="row" /></div>
        </aside>
      </div>
    </div>
  )
}

/** The field: its photograph, its name and age, how it is doing, and where it
 *  is in its season. */
function FieldCard({ farm, stages, state, several }: {
  farm: Farm; stages: CropInfo['stages']; state: FieldState; several: boolean
}) {
  const { t } = useFarmer()
  const navigate = useNavigate()
  const photo = fieldPhoto(farm)
  const track = stages.slice(0, -1)   // the last stage is the harvest itself
  const at = track.findIndex((s) => s.key === farm.stage)
  const now = at === -1 ? (farm.das > (track.at(-1)?.das[1] ?? 0) ? track.length : -1) : at
  // Five names side by side touched each other on a small phone: there, the
  // stage the crop is in and the one after it are named, and the ticks say the
  // rest. A screen reader hears them all, and a wider screen shows them all.
  const named = (i: number) => i === Math.min(now, track.length - 2) || i === Math.min(now, track.length - 2) + 1
  return (
    <section data-tour="farm" className={`${PANEL} p-2`}>
      <div className="relative h-[230px] overflow-hidden rounded-[22px] bg-leaf-deep lg:h-[250px]">
        {/* The largest thing on Home: fetched first, and phone-sized on a phone. */}
        {photo && <img onError={hideBroken} src={photo.src} srcSet={photo.srcSet || undefined} sizes={photo.sizes} alt=""
          width={photo.width} height={photo.height} fetchPriority="high" decoding="async"
          className="absolute inset-0 h-full w-full object-cover object-[center_70%]" />}
        <div aria-hidden className="absolute inset-0 bg-gradient-to-r from-black/55 via-black/25 to-transparent" />
        <div aria-hidden className="absolute inset-0 bg-gradient-to-t from-black/45 via-transparent to-black/20" />
        <div className="relative flex h-full flex-col justify-between p-5 text-white lg:p-6">
          <div className="flex items-start justify-between gap-3">
            {/* The place is also where a farmer with two fields changes field. */}
            {/* The label starts with the words on screen so voice control and
                TalkBack match what the farmer sees; the text wraps rather than
                running under the status pill. -my keeps the row's height. */}
            <button onClick={() => navigate('/app/fields')}
              aria-label={`${farm.village || farm.district}, ${farm.area_acres} ${t('acres')} — ${t('switchFarm')}`}
              className="-my-2.5 flex min-h-[44px] min-w-0 flex-col items-start gap-1.5 py-2.5 pr-2 text-left text-[14px] font-medium leading-tight drop-shadow active:opacity-80 sm:text-[15px]">
              <span className="flex min-w-0 items-center gap-1.5">
                <MapPin className="h-4 w-4 shrink-0" aria-hidden />
                {/* Wraps rather than cutting: "Bhandāra • 2 a…"
                    beside the status pill at 360 px dropped the field's size. */}
                <span className="min-w-0 line-clamp-3 break-words">{farm.village || farm.district} • {farm.area_acres} {t('acres')}</span>
                <ChevronDown className="h-4 w-4 shrink-0 opacity-80" aria-hidden />
              </span>
              {/* With several fields the way to the others is said in words: a
                  place name with a chevron was not read as a control. */}
              {several && (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-3 py-1 text-[14px] font-semibold text-leaf-deep shadow-sm drop-shadow-none">
                  <ArrowRightLeft className="h-4 w-4" aria-hidden /> {t('switchFarm')}
                </span>
              )}
            </button>
            <StatusPill state={state} />
          </div>
          <div className="pb-3">
            <h2 className="font-instrument-serif text-[42px] leading-none drop-shadow-sm lg:text-[52px]">{farm.crop_name}</h2>
            <p className="mt-2 text-[17px] drop-shadow"><span className="text-[26px] font-semibold tabular-nums">{farm.das}</span> {t('daysOld')}</p>
          </div>
        </div>
        <PhotoCurve />
      </div>
      {track.length > 0 && (
        <div className="px-2 pb-4 pt-2 sm:px-6">
          {/* A stage takes the width its longest word needs, so no language's
              word is split; each carries its own half of the line. */}
          <ol className="grid items-start" style={{ gridTemplateColumns: `repeat(${track.length}, minmax(min-content, 1fr))` }}>
            {track.map((s, i) => {
              const done = i < now
              const here = i === now
              return (
                <li key={s.key} className="relative flex flex-col items-center text-center" aria-current={here ? 'step' : undefined}>
                  {i > 0 && <span aria-hidden className={`absolute left-0 right-1/2 top-[13px] h-[3px] ${i <= now ? 'bg-[#4b8b3b]' : 'bg-soil-dark/10'}`} />}
                  {i < track.length - 1 && <span aria-hidden className={`absolute left-1/2 right-0 top-[13px] h-[3px] ${i < now ? 'bg-[#4b8b3b]' : 'bg-soil-dark/10'}`} />}
                  <span className={`relative flex h-7 w-7 items-center justify-center rounded-full ${
                    done ? 'bg-[#4b8b3b] text-white' : here ? 'bg-white ring-4 ring-ochre' : 'bg-white ring-2 ring-soil-dark/15'}`}>
                    {done && <Check className="h-4 w-4" strokeWidth={3} aria-hidden />}
                    {!done && !here && <span className="h-2.5 w-2.5 rounded-full bg-soil-dark/20" />}
                  </span>
                  <span className={`mt-2 text-[13px] leading-tight sm:text-[14px] ${named(i) ? '' : 'max-sm:sr-only'} ${
                    here ? 'rounded-xl bg-[#e3efd9] px-1 py-1 font-semibold text-leaf-deep sm:px-2.5' : 'px-0.5 text-soil-dark/80'}`}>
                    {s.name}
                  </span>
                </li>
              )
            })}
          </ol>
        </div>
      )}
    </section>
  )
}

/** How the field is doing, in one word and one colour: the largest claim on
 *  Home, so it says no more than the app knows (see fieldState). */
function StatusPill({ state }: { state: FieldState }) {
  const { t } = useFarmer()
  const look = {
    attention: { Icon: AlertTriangle, icon: 'text-ochre', text: 'text-[#8a5a17]', key: 'statusAttention' },
    treating: { Icon: Stethoscope, icon: 'text-[#9a6210]', text: 'text-[#7a4f12]', key: 'statusTreating' },
    healthy: { Icon: Leaf, icon: 'text-[#4b8b3b]', text: 'text-leaf-deep', key: 'statusHealthy' },
    quiet: { Icon: ShieldCheck, icon: 'text-[#4b8b3b]', text: 'text-leaf-deep', key: 'statusQuiet' },
  }[state]
  return (
    <span data-state={state} className={`inline-flex max-w-[52%] shrink-0 items-center gap-1.5 rounded-2xl bg-white px-3 py-1 text-[13px] font-semibold leading-tight shadow-sm sm:px-3.5 sm:py-1.5 sm:text-[14px] ${look.text}`}>
      <look.Icon className={`h-4 w-4 ${look.icon}`} aria-hidden />
      {t(look.key)}
    </span>
  )
}

/** The things a farmer comes to the app to do, and the trap count every
 *  crop's advice now asks for: it sat under the Alerts tab with no way in
 *  from here. */
function QuickActions() {
  const { t } = useFarmer()
  // Scanning, the main job, is the one wide solid card. The other four are an
  // even two by two at every width: the icon over its words on a phone, beside
  // them where there is room. Nothing else sits in a card, so no language runs
  // out of space, and the words always start on the same line.
  // active: shows the press at once, before a lazy screen has loaded.
  const tile = 'flex rounded-[22px] p-4 text-left transition-[transform,box-shadow,filter] duration-200 ease-out hover:-translate-y-0.5 active:brightness-95 motion-safe:active:scale-[0.98]'
  const card = `${tile} flex-col gap-3 bg-white text-soil-dark shadow-[0_10px_24px_-16px_rgba(43,29,18,0.45)] ring-1 ring-soil-dark/[0.07] hover:shadow-[0_16px_30px_-16px_rgba(43,29,18,0.5)] sm:min-h-[80px] sm:flex-row sm:items-center sm:gap-3.5`
  const badge = 'relative flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl'
  const label = 'min-w-0 text-[16px] font-semibold leading-snug'
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 className="text-[22px] font-semibold tracking-tight text-soil-dark">{t('qaTitle')}</h2>
        <p className="text-[15px] text-soil-dark/75">{t('qaSub')}</p>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Link to="/app/scan" data-tour="scan"
          className={`${tile} group col-span-2 min-h-[88px] items-center gap-4 bg-gradient-to-br from-[#3a7d45] to-[#24552d] text-white shadow-[0_14px_28px_-14px_rgba(29,74,44,0.85)] hover:shadow-[0_18px_32px_-14px_rgba(29,74,44,0.9)] sm:px-5`}>
          <span className={`${badge} bg-white/15`}><Camera className="h-7 w-7" strokeWidth={1.9} aria-hidden /></span>
          <span className="min-w-0 flex-1 text-[18px] font-semibold leading-snug">{t('qaScan')}</span>
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-white/15 transition-colors group-hover:bg-white/25" aria-hidden>
            <ChevronRight className="h-5 w-5" />
          </span>
        </Link>
        <Link to="/app/live" data-tour="live" className={card}>
          <span className={`${badge} bg-[#fde5df] text-[#b5381c]`}>
            <Video className="h-7 w-7" strokeWidth={1.9} aria-hidden />
            <span className="absolute -right-0.5 -top-0.5 h-3 w-3 rounded-full bg-[#c2401f] ring-2 ring-white motion-safe:animate-pulse" aria-hidden />
          </span>
          <span className={label}>{t('qaLive')}</span>
        </Link>
        <Link to="/app/spray" className={card}>
          <span className={`${badge} bg-[#fbe9c4] text-[#9a6210]`}><FlaskConical className="h-7 w-7" strokeWidth={1.9} aria-hidden /></span>
          <span className={label}>{t('qaSpray')}</span>
        </Link>
        <button onClick={() => askKrishi()} className={card}>
          <span className={`${badge} bg-[#dcebf7] text-[#1f5f8f]`}><BookOpen className="h-7 w-7" strokeWidth={1.9} aria-hidden /></span>
          <span className={label}>{t('qaAdvice')}</span>
        </button>
        <Link to="/app/alerts#traps" className={card}>
          <span className={`${badge} bg-[#efe6d6] text-[#6b4a1c]`}><Bug className="h-7 w-7" strokeWidth={1.9} aria-hidden /></span>
          <span className={label}>{t('trig_trap')}</span>
        </Link>
      </div>
    </section>
  )
}

/** What to go and look at in the field today, with a picture of what it is. */
function FieldChecks({ alerts, stage }: { alerts: AlertView[]; stage: string }) {
  const { t } = useFarmer()
  return (
    <section data-tour="checks" className={`${PANEL} p-5 lg:p-6`}>
      <div className="flex items-start gap-3">
        <span className="hidden h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#e3efd9] text-[#2f6a39] sm:flex">
          <CalendarCheck className="h-6 w-6" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-[20px] font-semibold tracking-tight sm:text-[22px]">{t('todayChecks')}</h2>
          <p className="text-[14px] text-soil-dark/75 sm:text-[15px]">{t('checksSub').replace('{stage}', stage)}</p>
        </div>
        {alerts.length > 0 && (
          <Link to="/app/alerts" className="-my-2 shrink-0 flex min-h-[44px] items-center gap-1 whitespace-nowrap text-[15px] font-medium text-leaf-deep hover:underline">
            {t('seeAll')} <ArrowRight className="h-4 w-4" aria-hidden />
          </Link>
        )}
      </div>
      {alerts.length === 0 ? (
        <p className="mt-4 flex items-center gap-3 rounded-2xl bg-[#f1f6ec] p-4 text-[15px] text-soil-dark/85">
          <ShieldCheck className="h-6 w-6 shrink-0 text-[#4b8b3b]" aria-hidden /> {t('noChecks')}
        </p>
      ) : (
        <ul className="mt-4 space-y-3">
          {alerts.slice(0, 3).map((a) => {
            const r = RISK[a.level]
            return (
              <li key={a.id}>
                <Link to="/app/alerts" className={`flex items-center gap-3 rounded-[20px] p-2.5 ring-1 ring-soil-dark/[0.05] transition-colors hover:brightness-[0.98] sm:gap-4 sm:p-3 ${r.row}`}>
                  <PestPhoto target={a.target} />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <Bug className="hidden h-5 w-5 text-ember sm:block" aria-hidden />
                      <span className="text-[16px] font-semibold sm:text-[17px]">{a.name}</span>
                      <span className={`rounded-full px-2.5 py-0.5 text-[13px] font-medium ${r.pill}`}>{t(r.key)}</span>
                    </span>
                    <span className="mt-1 block text-[14px] leading-snug text-soil-dark/85 line-clamp-2 sm:text-[15px]">{a.tasks[0] ?? a.reason}</span>
                  </span>
                  <span className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-full bg-white/80 text-soil-dark/70 sm:flex" aria-hidden>
                    <ChevronRight className="h-5 w-5" />
                  </span>
                </Link>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

const dayLabel = (iso: string, lang: Lang) =>
  new Date(iso + 'T00:00:00').toLocaleDateString(dateLocale(lang), { day: 'numeric', month: 'short' })

/** The weather at the field: now, the one thing it means, and the days ahead. */
function WeatherPanel({ v, loading, error, savedAt, onRetry }: {
  v: WeatherView | null | undefined; loading: boolean; error: Error | null; savedAt: number | null; onRetry: () => void
}) {
  const { t, lang } = useFarmer()
  if (!v && loading) return <div className={`${PANEL} h-[360px] motion-safe:animate-pulse`} />
  // A panel that quietly vanishes reads as "no weather worth mentioning";
  // the farmer is told it could not be fetched, and can ask again.
  if (!v) {
    return (
      <section data-tour="weather" className={`${PANEL} p-4 sm:p-5`}>
        <PanelHead icon={CloudRain} title={t('weatherUnavailable')} />
        {error && <div className="mt-3"><FarmerError error={error} onRetry={onRetry} /></div>}
      </section>
    )
  }
  const c = v.current
  const urgent = v.advisories.find((a) => a.rule !== 'spray_window' && a.severity !== 'info')
  // Dry days ahead, counted from tomorrow, for the line under the warning.
  let dry = 0
  for (const day of v.daily.slice(1)) {
    if ((day.rain ?? 0) >= 1 || (day.prob ?? 0) >= 50) break
    dry++
  }
  const sub = urgent && (urgent.category === 'irrigation' || urgent.category === 'heat') && dry >= 2
    ? t('noRainDays').replace('{n}', String(dry))
    : urgent?.text.split(/(?<=[.।])\s/)[0]
  const stat = (Icon: typeof Droplets, value: string, label: string) => (
    <div className="flex flex-col items-center gap-0.5 px-2.5 text-center sm:px-3">
      <Icon className="h-5 w-5 text-sky-700" aria-hidden />
      <span className="text-[16px] font-semibold leading-tight tabular-nums sm:whitespace-nowrap">{value}</span>
      <span className="text-[13px] text-soil-dark/75">{label}</span>
    </div>
  )
  return (
    <section data-tour="weather" className={`${PANEL} p-4 sm:p-5`}>
      {error && <div className="mb-3"><LastKnown at={savedAt} onRetry={onRetry} /></div>}
      <div className="flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:gap-3">
        <div className="flex items-center gap-3">
          <SkyIcon code={c.code} night={c.is_day === 0} className="h-14 w-14" />
          <div>
            <p className="text-[40px] font-semibold leading-none tabular-nums">{c.temp != null ? Math.round(c.temp) : '–'}<span className="align-top text-[22px]">°C</span></p>
            {c.code != null && <p className="mt-1 text-[15px] text-soil-dark/85">{t(wmoKey(c.code))}</p>}
          </div>
        </div>
        <div className="grid grid-cols-3 divide-x divide-soil-dark/10 rounded-2xl bg-[#f5f7f1] py-2 sm:flex sm:bg-transparent sm:py-0">
          {stat(Droplets, `${c.rh ?? '–'}%`, t('humidity'))}
          {stat(CloudRain, `${c.prob_3h ?? '–'}%`, t('wRain'))}
          {stat(Wind, `${c.wind ?? '–'} ${t('unitKmh')}`, t('wWind'))}
        </div>
      </div>
      <WeatherAge v={v} tone="panel" />
      {urgent && (
        <Link to="/app/weather" className="mt-4 flex items-center gap-3 rounded-2xl bg-[#fbf0dc] p-3.5 transition-colors hover:bg-[#f8e8cc]">
          <Droplet className="h-7 w-7 shrink-0 text-ochre" fill="currentColor" aria-hidden />
          <span className="min-w-0 flex-1">
            <span className="block text-[16px] font-semibold text-[#8a5a17]">{urgent.title}</span>
            {sub && <span className="block text-[14px] text-soil-dark/80 line-clamp-2">{sub}</span>}
          </span>
          <ChevronRight className="h-5 w-5 shrink-0 text-soil-dark/60" aria-hidden />
        </Link>
      )}
      <div className="mt-5 flex items-center justify-between">
        <h3 className="text-[17px] font-semibold">{t('w5Day')}</h3>
        <Link to="/app/weather" className="-my-2 flex min-h-[44px] items-center gap-1 text-[15px] font-medium text-leaf-deep hover:underline">
          {t('viewFull')} <ArrowRight className="h-4 w-4" aria-hidden />
        </Link>
      </div>
      {/* Five tiles in ~280px at 360: tight gaps, and a date that may wrap
          inside its tile rather than push the last one off the card. */}
      <div className="mt-3 grid grid-cols-5 gap-1.5 sm:gap-2">
        {v.daily.slice(0, 5).map((day) => (
          <div key={day.on} className="flex min-w-0 flex-col items-center gap-1.5 rounded-2xl bg-[#f5f7f1] px-0.5 py-3">
            <span className="text-center text-[13px] leading-tight text-soil-dark/80">{dayLabel(day.on, lang)}</span>
            <SkyIcon code={day.code} night={false} className="h-7 w-7" />
            <span className="text-[16px] font-semibold tabular-nums">{day.tmax != null ? Math.round(day.tmax) : '–'}°</span>
            <span className="text-[13px] text-soil-dark/70 tabular-nums">{day.tmin != null ? Math.round(day.tmin) : '–'}°</span>
          </div>
        ))}
      </div>
    </section>
  )
}

/** How far through its season the crop is, and when it will be ready —
 *  from this field's own temperatures where the app has them. */
function SeasonCard({ farm }: { farm: Farm }) {
  const { t, lang } = useFarmer()
  const eh = farm.expected_harvest
  if (!eh) return null
  const on = new Date(eh.on + 'T00:00:00')
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Math.round((on.getTime() - today.getTime()) / 86400000)
  // How sure the prediction is decides how wide the window is said to be.
  const spread = eh.confidence === 'high' ? 2 : eh.confidence === 'medium' ? 4 : 7
  const a = Math.max(0, days - spread)
  const b = days + spread
  const pct = Math.round(Math.min(1, farm.das / Math.max(1, farm.das + Math.max(0, days))) * 100)
  const from = new Date(on.getTime() - spread * 86400000)
  const to = new Date(on.getTime() + spread * 86400000)
  const fmt = (dt: Date, withMonth: boolean) =>
    dt.toLocaleDateString(dateLocale(lang), withMonth ? { day: 'numeric', month: 'short' } : { day: 'numeric' })
  const window = from.getMonth() === to.getMonth() ? `${fmt(from, false)} – ${fmt(to, true)}` : `${fmt(from, true)} – ${fmt(to, true)}`
  return (
    <section className={`${PANEL} p-5`}>
      <div className="flex items-start gap-3">
        <Wheat className="h-8 w-8 shrink-0 text-ochre" aria-hidden />
        <div>
          {/* Not "This season": the card below it (closing the season) has that
              title, and two cards with one name read as a duplicate. */}
          <h2 className="text-[20px] font-semibold tracking-tight">{t('expectedHarvest')}</h2>
          <p className="text-[15px] text-soil-dark/80">
            {days <= 0 ? t('harvestDue') : t('harvestAway').replace('{a}', String(a)).replace('{b}', String(b))}
          </p>
        </div>
      </div>
      <div className="mt-4 rounded-2xl bg-[#f5f7f1] p-4">
        <div className="h-3 rounded-full bg-soil-dark/10">
          <div className="h-3 rounded-full bg-gradient-to-r from-[#4b8b3b] to-[#78b04a]" style={{ width: `${pct}%` }} />
        </div>
        <p className="mt-2 text-right text-[13px] text-soil-dark/75">{t('pctComplete').replace('{p}', String(pct))}</p>
        <p className="mt-3 flex items-center gap-2 text-[16px]">
          <CalendarDays className="h-5 w-5 shrink-0 text-leaf-deep" aria-hidden />
          <span className="whitespace-nowrap font-semibold tabular-nums">{window}</span>
        </p>
      </div>
    </section>
  )
}

function RecentProblems({ problems }: { problems: ProblemView[] }) {
  const { t } = useFarmer()
  return (
    <section className={`${PANEL} p-5`}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex min-w-0 items-center gap-2 text-[18px] font-semibold tracking-tight sm:text-[20px]">
          <Clock className="h-6 w-6 shrink-0 text-leaf-deep" aria-hidden /> {t('recentProblems')}
        </h2>
        {problems.length > 0 && (
          <Link to="/app/history" className="-my-2 flex min-h-[44px] shrink-0 items-center gap-1 whitespace-nowrap text-[15px] font-medium text-leaf-deep hover:underline">
            {t('seeAll')} <ArrowRight className="h-4 w-4" aria-hidden />
          </Link>
        )}
      </div>
      {problems.length === 0 ? (
        <p className="mt-3 text-[15px] text-soil-dark/75">{t('noProblems')}</p>
      ) : (
        <ul className="mt-3 space-y-2">
          {problems.slice(0, 2).map((p) => <li key={p.id}><ProblemRow p={p} /></li>)}
        </ul>
      )}
    </section>
  )
}

export function FollowUp({ id, name, dueOn, onDone }: {
  id: number; name: string | null; dueOn: string; onDone: () => void
}) {
  const { t, lang } = useFarmer()
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  // Sent to an officer: said in ember. Every other saved answer is good news.
  const [escalated, setEscalated] = useState(false)
  // Answering on a shared demo field edits what the next visitor walks into,
  // so the server refuses it; the buttons would only be able to fail.
  const readOnly = useReadOnlyFarm() !== null
  // "It got worse" goes to a district officer, so it asks for a photo and the
  // farmer's own words first rather than sending an empty case.
  const [reporting, setReporting] = useState(false)
  // Asked first. "The same" from a field nobody had treated yet was read as a
  // treatment that failed, and sent to an expert as one.
  const [treated, setTreated] = useState<Treated | null>(null)
  const send = async (r: 'improved' | 'no_change' | 'got_worse',
                      evidence?: { photo: Blob | null; note: string }) => {
    if (!treated) return
    setBusy(r)
    setFailed(false)
    setMsg(null)
    try {
      let out: { message?: string; next_followup?: { due_on: string } } = {}
      try {
        out = await api.followup(id, r, lang, evidence, treated)
      } catch (e) {
        // Already answered: an earlier tap got through and only its reply was
        // lost. The answer is saved — saying "did not save" here is what made
        // farmers think it never had.
        // A 404 is a question an answer about the same disease already settled.
        if (!(e instanceof ApiError && (e.status === 409 || (e.status === 404 && r !== 'got_worse')))) throw e
      }
      setReporting(false)
      // Said at once, in the card, then the card goes. Waiting for the whole
      // home screen to reload before anything changed read as nothing saved.
      setEscalated(Boolean(out.message))
      setMsg(out.message ?? (r === 'improved' ? t('followupSavedBetter') : t('followupSavedSame')))
      setTimeout(onDone, out.message ? 2500 : 1200)
    } catch {
      // "It got worse" carries a photo and the farmer's own words to a district
      // officer. Losing it without a word is the worst of the three to lose.
      // The slot it lands in is already ember, and onDone is NOT called: the
      // card stays, with the buttons live.
      setMsg(t('notSaved'))
      setFailed(true)
    } finally {
      setBusy(null)
    }
  }
  const choose = (r: 'improved' | 'no_change' | 'got_worse') => {
    setMsg(null)
    setFailed(false)
    if (r === 'got_worse') setReporting(true)
    else void send(r)
  }
  // A saved answer replaces the buttons; a failed one keeps them under the
  // error, so the farmer can try again.
  const done = msg !== null && !failed
  const did = ([['yes', t('treatedYes')], ['partly', t('treatedPartly')], ['no', t('treatedNo')]] as const)
  const choices = ([['improved', t('improved'), 'bg-leaf text-cream'], ['no_change', t('noChange'), 'bg-white border border-soil-dark/20'], ['got_worse', t('gotWorse'), 'bg-ember text-cream']] as const)
  // The same disease may be asked about again some days later: the date says
  // which round this is.
  const when = new Date(dueOn + 'T00:00:00').toLocaleDateString(dateLocale(lang), { day: 'numeric', month: 'short' })
  return (
    <Card className="p-4 border-ochre/40 bg-ochre/5">
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-[16px] font-semibold leading-snug">{t('treatedAsk')}</p>
        <p className="text-[13px] text-soil-dark/75 shrink-0">{when}</p>
      </div>
      {name && <p className="text-[13px] text-soil-dark/75 mt-0.5">{name}</p>}
      {done ? (
        <p role="status" className={`mt-2 text-sm font-medium ${escalated ? 'text-ember' : 'text-leaf-deep'}`}>{msg}</p>
      ) : readOnly ? (
        <p className="mt-2 text-[13px] text-soil-dark/75">{t('demoReadOnlyShort')}</p>
      ) : (
        <>
        {failed && <p role="alert" className="mt-2 text-sm text-ember">{msg}</p>}
        <div role="group" aria-label={t('treatedAsk')} className="mt-3 grid grid-cols-3 gap-2">
          {did.map(([k, label]) => (
            <button key={k} onClick={() => setTreated(k)} aria-pressed={treated === k} disabled={busy !== null}
              className={`min-h-[48px] rounded-xl px-1 text-[15px] font-medium leading-tight active:brightness-95 ${
                treated === k ? 'bg-[#2f6a39] text-white' : 'bg-white border border-soil-dark/20'}`}>
              {label}
            </button>
          ))}
        </div>
        {treated && (
        <>
        <p className="mt-4 text-[16px] font-semibold leading-snug">{t('cropNow')}</p>
        <div role="group" aria-label={t('cropNow')} className="mt-2.5 grid grid-cols-3 gap-2">
          {choices.map(([r, label, cls]) => (
            <button key={r} onClick={() => choose(r)} disabled={busy !== null} className={`min-h-[48px] rounded-xl px-1 text-[15px] font-medium leading-tight active:brightness-95 ${cls}`}>
              {busy === r ? <Loader2 className="w-4 h-4 animate-spin mx-auto" /> : label}
            </button>
          ))}
        </div>
        </>
        )}
        </>
      )}
      {reporting && !done && (
        <ReportSheet busy={busy !== null} onCancel={() => setReporting(false)}
          onSend={(ev) => void send('got_worse', ev)} />
      )}
    </Card>
  )
}
