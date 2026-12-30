// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Bug, CloudRain, Gauge, Loader2, TriangleAlert } from 'lucide-react'
import type { Lang, TargetView, TrapReading } from '../../api/types'
import { api } from '../../api/client'
import { isoDay } from '../../lib/dates'
import { useAsync } from '../../lib/hooks'
import { dateLocale } from '../../lib/i18n'
import { atLevelNotYet, nightsNeeded, trapRuleLabel } from '../../lib/traps'
import { useFarmer } from '../FarmerContext'
import { FIELD, LABEL, PANEL, PRESS, PRIMARY } from '../tokens'
import { FarmerError, PanelHead } from '../ui'

/** YYYY-MM-DD for a day `back` days before today, on this phone's calendar. */
function dayBack(back: number): string {
  const d = new Date()
  d.setDate(d.getDate() - back)
  return isoDay(d)
}

/** "Today" / "Yesterday" in the farmer's language, from the browser itself. */
function relDay(back: number, lang: Lang): string {
  const s = new Intl.RelativeTimeFormat(dateLocale(lang), { numeric: 'auto' }).format(-back, 'day')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

const dayNum = (iso: string) => String(Number(iso.slice(8, 10)))
const weekday = (iso: string, lang: Lang) => new Date(iso + 'T00:00:00').toLocaleDateString(dateLocale(lang), { weekday: 'short' })

/** Moths per trap for each night this pest was counted, worked out as the
 *  warning is (backend/app/engine/risk.py, score_traps): a count over several
 *  nights is shared among the nights it covers, two counts of one night are
 *  pooled over all their traps, and a light trap is not held against a
 *  pheromone trap's level. A device that sends a night again is correcting
 *  itself: only its newest count for that night stands. A chart that disagreed with the warning would be
 *  worse than none. */
function perNight(readings: TrapReading[], target: string): Map<string, number> {
  const pooled = new Map<string, { moths: number; traps: number }>()
  const sent = new Set<string>()
  for (const r of [...readings].sort((a, b) => b.id - a.id)) {
    if (r.target !== target || r.trap_type !== 'pheromone') continue
    for (let i = 0; i < r.nights; i++) {
      const d = new Date(r.recorded_on + 'T00:00:00')
      d.setDate(d.getDate() - i)
      const night = isoDay(d)
      if (r.device_id != null) {
        const key = `${r.device_id}|${night}`
        if (sent.has(key)) continue
        sent.add(key)
      }
      const had = pooled.get(night) ?? { moths: 0, traps: 0 }
      pooled.set(night, { moths: had.moths + r.count / r.nights, traps: had.traps + r.traps })
    }
  }
  return new Map([...pooled].map(([night, p]) => [night, p.moths / p.traps]))
}

const oneDecimal = (n: number) => Math.round(n * 10) / 10

/** A whole number between the server's own limits, or null. An emptied box used
 *  to go as NaN and come back as a refusal the farmer could not read. */
const whole = (v: string, min: number, max: number): number | null => {
  const n = /^\d+$/.test(v.trim()) ? parseInt(v, 10) : null
  return n !== null && n >= min && n <= max ? n : null
}

/** What the farmer counts and measures on this field, in one card: the
 *  pheromone traps on one side and the rain gauge (or a sensor) on the other.
 *  Both used to be forms that swallowed what was typed. Now each shows the
 *  last week it was given, so a reading is something to look at, not lose. */
export default function FieldReadings({ crop, onSaved }: { crop: string; onSaved: () => void }) {
  const { t } = useFarmer()
  return (
    <section className={`${PANEL} p-5 lg:p-6`}>
      <PanelHead icon={Gauge} title={t('readingsTitle')} sub={t('readingsSub')} />
      <div className="mt-5 grid gap-6 lg:grid-cols-2 lg:gap-0 lg:divide-x lg:divide-soil-dark/[0.08]">
        {/* No crop known (the home answer never arrived): rain can still be written down. */}
        {crop && <div className="min-w-0 lg:pr-8"><Traps crop={crop} onSaved={onSaved} /></div>}
        <div className={`min-w-0 ${crop ? 'border-t border-soil-dark/[0.08] pt-6 lg:border-t-0 lg:pl-8 lg:pt-0' : ''}`}><Rain onSaved={onSaved} /></div>
      </div>
    </section>
  )
}

function Half({ icon: Icon, title }: { icon: typeof Bug; title: string }) {
  return (
    <h3 className="flex items-center gap-2 text-[17px] font-semibold text-soil-dark">
      <Icon className="h-5 w-5 text-[#2f6a39]" aria-hidden /> {title}
    </h3>
  )
}

function Traps({ crop, onSaved }: { crop: string; onSaved: () => void }) {
  const { farmId, lang, t } = useFarmer()
  const kb = useAsync(() => api.targets(lang, crop), [lang, crop], ['targets', lang, crop].join(':'))
  const pests: TargetView[] = (kb.data ?? []).filter((x) => x.kind === 'pest')
    .sort((a, b) => Number(b.trap != null) - Number(a.trap != null))
  const [chosen, setTarget] = useState<string | null>(null)
  const target = chosen ?? pests[0]?.id ?? ''
  const rule = pests.find((p) => p.id === target)?.trap ?? null
  // Only a nightly level can be drawn across a chart of nights; a weekly one
  // is a total, and it is said in words beside the pest's name.
  const line = rule?.per === 'night' ? rule.etl : null
  const [count, setCount] = useState('')
  const [traps, setTraps] = useState('3')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ text: string; tone: 'ok' | 'warn' | 'bad' } | null>(null)
  const readings = useAsync(() => api.traps(farmId!), [farmId], ['traps', farmId!].join(':'))
  // Home's "Trap count" tile lands here: the form sits below today's checks.
  const { hash } = useLocation()
  useEffect(() => {
    if (hash === '#traps') document.getElementById('traps')?.scrollIntoView({ block: 'start' })
  }, [hash, pests.length])

  // One bar per night for the last seven, for this pest only. A night with no
  // count is an empty slot, so the axis is the calendar and a gap reads as a gap.
  const nights = Array.from({ length: 7 }, (_, i) => dayBack(6 - i))
  const caught = perNight(readings.data ?? [], target)
  const values = nights.map((d) => caught.get(d) ?? null)
  const top = Math.max(1, line ?? 0, ...values.map((v) => v ?? 0)) * 1.15
  const spoken = nights.flatMap((d, i) => values[i] == null ? [] : [`${weekday(d, lang)} ${dayNum(d)}: ${oneDecimal(values[i]!)}`])

  const moths = whole(count, 0, 100000)
  const trapsSet = whole(traps, 1, 100)

  const save = async () => {
    if (moths === null || trapsSet === null) return
    setBusy(true)
    setMsg(null)
    try {
      const r = await api.addTrap(farmId!, { target, count: moths, traps: trapsSet, nights: 1, trap_type: 'pheromone' })
      const fired = r.fired.some((f) => f.trigger === 'trap' && f.target === target)
      // At a nightly level that needs more nights than this one: no alert
      // yet, and the farmer is told how many more, not just "Recorded".
      setMsg(fired
        ? { text: rule?.per === 'arrival' ? t('trapArrived') : `${t('level_high')} — ${t('trig_trap')}`, tone: 'warn' }
        : rule && atLevelNotYet(rule, moths, trapsSet)
          ? { text: t('trapAboveOnce').replace('{n}', String(nightsNeeded(rule))), tone: 'ok' }
          : { text: t('trapRecorded'), tone: 'ok' })
      setCount('')
      readings.reload()
      onSaved()
    } catch {
      setMsg({ text: t('notSaved'), tone: 'bad' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div id="traps" className="scroll-mt-24 space-y-4">
      <div>
        <Half icon={Bug} title={t('trapsShort')} />
        <p className="mt-1 text-[14px] text-soil-dark/75">{t('trapsSubLevel')}</p>
      </div>
      {kb.error && !kb.data && <FarmerError error={kb.error} onRetry={kb.reload} />}
      <label className={LABEL}>
        {t('trapPest')}
        <select className={FIELD} value={target} onChange={(e) => { setTarget(e.target.value); setMsg(null) }}>
          {pests.map((p) => <option key={p.id} value={p.id}>{p.name}{trapRuleLabel(p.trap, t)}</option>)}
        </select>
      </label>

      {/* Not an empty chart when the counts could not be fetched: that would say
          no moths were ever caught. */}
      {readings.error && !readings.data ? <FarmerError error={readings.error} onRetry={readings.reload} /> : (
        <figure className="rounded-[20px] bg-[#f5f7f1] px-3 pb-2.5 pt-3">
          <figcaption className="flex items-baseline justify-between gap-2 text-[13px] text-soil-dark/70">
            <span>{t('trapLast7')}</span>
            {line != null && (
              <span className="flex shrink-0 items-center gap-1.5 font-semibold tabular-nums text-ember">
                <span className="w-5 border-t-2 border-dashed border-ember/60" aria-hidden /> {line}
              </span>
            )}
          </figcaption>
          <div role="img" aria-label={[t('trapLast7'), ...spoken].join('. ')}>
            <div className="relative mt-2 h-24">
              {line != null && (
                <div className="absolute inset-x-0 border-t-2 border-dashed border-ember/60" style={{ bottom: `${(line / top) * 100}%` }} />
              )}
              <div className="absolute inset-0 flex items-end gap-1.5">
                {values.map((v, i) => {
                  const over = v != null && line != null && v >= line
                  return (
                    <div key={nights[i]} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end">
                      {v != null && <span className={`mb-0.5 text-[13px] font-semibold tabular-nums ${over ? 'text-ember' : 'text-soil-dark/80'}`}>{oneDecimal(v)}</span>}
                      {v != null
                        ? <span className={`w-full max-w-[28px] rounded-t-md ${over ? 'bg-ember' : 'bg-[#4b8b3b]/75'}`} style={{ height: `${Math.max(4, (v / top) * 100)}%` }} />
                        : <span className="mb-1 h-1.5 w-1.5 rounded-full bg-soil-dark/20" />}
                    </div>
                  )
                })}
              </div>
            </div>
            <div className="mt-1.5 flex gap-1.5 text-center text-[13px] leading-tight text-soil-dark/70">
              {nights.map((d) => <span key={d} className="min-w-0 flex-1"><span className="block font-semibold text-soil-dark/80">{dayNum(d)}</span>{weekday(d, lang)}</span>)}
            </div>
          </div>
        </figure>
      )}
      {rule == null && pests.length > 0 && <p className="text-[13px] text-soil-dark/70">{t('trapNoEtl')}</p>}

      <div className="grid grid-cols-2 gap-3">
        <label className={LABEL}>
          {t('mothsCaught')}
          <input className={FIELD} type="number" inputMode="numeric" min="0" max="100000" placeholder="0" value={count} onChange={(e) => setCount(e.target.value)} />
        </label>
        <label className={LABEL}>
          {t('trapCount')}
          <input className={FIELD} type="number" inputMode="numeric" min="1" max="100" value={traps} onChange={(e) => setTraps(e.target.value)} />
        </label>
      </div>
      <button onClick={save} disabled={busy || !target || moths === null || trapsSet === null} className={PRIMARY}>
        {busy && <Loader2 className="h-5 w-5 animate-spin" />}
        {t('record')}
      </button>
      {msg && (
        <p role={msg.tone === 'bad' ? 'alert' : 'status'}
          className={`flex items-center justify-center gap-2 text-center text-[15px] font-medium ${msg.tone === 'ok' ? 'text-leaf-deep' : 'text-ember'}`}>
          {msg.tone === 'warn' && <TriangleAlert className="h-5 w-5 shrink-0" aria-hidden />} {msg.text}
        </p>
      )}
    </div>
  )
}

const RAIN_PICKS = [0, 5, 10, 25, 50]

/** What the server will take (SensorIn, backend/app/routers/farmer.py). A
 *  number outside it is a slip of the finger, and "did not save, try again"
 *  would have the farmer send the same slip twice. */
const LIMITS = { rain_mm: [0, 1000], t_min: [-10, 55], t_max: [-10, 55], rh_max: [0, 100] } as const

/** A reading typed in by hand, from a gauge or a thermometer. A device posts
 *  its own with a key (POST /api/device/sensor, docs/INTEGRATIONS.md) and
 *  shows here in the last seven days beside the typed ones. */
function Rain({ onSaved }: { onSaved: () => void }) {
  const { farmId, lang, t } = useFarmer()
  const [back, setBack] = useState(0)
  const [rain, setRain] = useState('')
  const [tmin, setTmin] = useState('')
  const [tmax, setTmax] = useState('')
  const [rh, setRh] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null)
  const recent = useAsync(() => api.sensor(farmId!), [farmId], ['sensor', farmId!].join(':'))

  const save = async () => {
    setMsg(null)
    // Only the boxes that were filled: an empty one is "not read", and must not
    // reach the server as a value that clears what a sensor already gave.
    const reading: Partial<Record<keyof typeof LIMITS, number>> = {}
    for (const [k, v] of [['rain_mm', rain], ['t_min', tmin], ['t_max', tmax], ['rh_max', rh]] as const) {
      if (v !== '') reading[k] = Number(v)
    }
    const slip = Object.entries(reading).some(([k, v]) => {
      const [lo, hi] = LIMITS[k as keyof typeof LIMITS]
      return !(v >= lo && v <= hi)
    }) || (reading.t_min != null && reading.t_max != null && reading.t_min > reading.t_max)
    if (slip) return setMsg({ text: t('readingCheckNumbers'), ok: false })

    setBusy(true)
    try {
      await api.addSensor(farmId!, [{ on: dayBack(back), ...reading }])
      setRain(''); setTmin(''); setTmax(''); setRh('')
      // The reading is kept from here on. If only the risk check failed, "did
      // not save" would be untrue; it is used at the next check instead.
      const checked = await api.runRisk(farmId!).then(() => true, () => false)
      setMsg({ text: t(checked ? 'readingSaved' : 'trapRecorded'), ok: true })
      recent.reload()
      onSaved()
    } catch {
      setMsg({ text: t('notSaved'), ok: false })
    } finally {
      setBusy(false)
    }
  }

  const chip = (on: boolean) =>
    `min-h-[44px] rounded-full px-4 text-[15px] font-semibold ring-1 transition-colors ${PRESS} ${on ? 'bg-[#2f6a39] text-white ring-[#2f6a39]' : 'bg-[#f5f7f1] text-soil-dark ring-soil-dark/10 hover:bg-[#eef3e6]'}`
  // A probe that sends only soil values has nothing to show in this list.
  const shown = (recent.data ?? []).filter((r) => [r.rain_mm, r.t_min, r.t_max, r.rh_max].some((v) => v != null))
  const empty = rain === '' && tmin === '' && tmax === '' && rh === ''

  return (
    <div className="space-y-4">
      <Half icon={CloudRain} title={t('rainShort')} />
      <div className="flex gap-2" role="group" aria-label={t('readingDay')}>
        {[0, 1].map((b) => <button key={b} type="button" onClick={() => setBack(b)} aria-pressed={back === b} className={chip(back === b)}>{relDay(b, lang)}</button>)}
      </div>
      <div>
        <p className={LABEL}>{t('rainMm')}</p>
        <div className="mt-1.5 flex flex-wrap gap-2">
          {RAIN_PICKS.map((mm) => (
            <button key={mm} type="button" onClick={() => setRain(String(mm))} aria-pressed={rain === String(mm)} className={chip(rain === String(mm))}>{mm}</button>
          ))}
          <input className={`${FIELD} !mt-0 !w-32`} type="number" inputMode="decimal" min="0" max="1000" placeholder={t('unitMm')}
            aria-label={t('rainMm')} value={rain} onChange={(e) => setRain(e.target.value)} />
        </div>
      </div>
      <div className="rounded-[20px] bg-[#f8f6f0] p-3">
        <p className="text-[13px] font-medium text-soil-dark/70">{t('sensorOptional')}</p>
        <div className="mt-1 grid grid-cols-3 items-end gap-2">
          <label className={LABEL}>{t('sensorTmin')}<input className={FIELD} type="number" min="-10" max="55" value={tmin} onChange={(e) => setTmin(e.target.value)} /></label>
          <label className={LABEL}>{t('sensorTmax')}<input className={FIELD} type="number" min="-10" max="55" value={tmax} onChange={(e) => setTmax(e.target.value)} /></label>
          <label className={LABEL}>{t('sensorRh')}<input className={FIELD} type="number" inputMode="decimal" min="0" max="100" value={rh} onChange={(e) => setRh(e.target.value)} /></label>
        </div>
      </div>
      <button onClick={save} disabled={busy || empty} className={PRIMARY}>
        {busy && <Loader2 className="h-5 w-5 animate-spin" />}
        {t('saveReading')}
      </button>
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={`text-center text-[15px] font-medium ${msg.ok ? 'text-leaf-deep' : 'text-ember'}`}>{msg.text}</p>}
      {recent.error && !recent.data && <FarmerError error={recent.error} onRetry={recent.reload} />}
      {shown.length > 0 && (
        <div>
          <p className="text-[13px] text-soil-dark/70">{t('recentReadings')}</p>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">
            {shown.map((r) => (
              <li key={r.on} className="rounded-full bg-[#eef4f8] px-3 py-1 text-[13px] text-[#1f4a63]">
                <span className="font-semibold">{weekday(r.on, lang)} {dayNum(r.on)}</span>
                {r.rain_mm != null && <> · {r.rain_mm} {t('unitMm')}</>}
                {(r.t_min != null || r.t_max != null) && <> · {[r.t_min, r.t_max].filter((v) => v != null).join('–')}°C</>}
                {r.rh_max != null && <> · {r.rh_max}%</>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
