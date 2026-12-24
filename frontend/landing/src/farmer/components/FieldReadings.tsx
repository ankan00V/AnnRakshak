// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { Bug, CloudRain, Gauge, Loader2 } from 'lucide-react'
import type { Lang, TargetView } from '../../api/types'
import { api } from '../../api/client'
import { useAsync } from '../../lib/hooks'
import { bcp47 } from '../../lib/i18n'
import { useFarmer } from '../FarmerContext'
import { FIELD, LABEL, PANEL, PRESS, PRIMARY } from '../tokens'
import { PanelHead } from '../ui'

/** YYYY-MM-DD for a day `back` days before today, in the phone's own calendar. */
function isoDay(back: number): string {
  const d = new Date()
  d.setDate(d.getDate() - back)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** "Today" / "Yesterday" in the farmer's language, from the browser itself. */
function relDay(back: number, lang: Lang): string {
  const s = new Intl.RelativeTimeFormat(bcp47(lang), { numeric: 'auto' }).format(-back, 'day')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

const dayNum = (iso: string) => String(Number(iso.slice(8, 10)))
const weekday = (iso: string, lang: Lang) => new Date(iso + 'T00:00:00').toLocaleDateString(bcp47(lang), { weekday: 'short' })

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
        <div className="min-w-0 lg:pr-8"><Traps crop={crop} onSaved={onSaved} /></div>
        <div className="min-w-0 border-t border-soil-dark/[0.08] pt-6 lg:border-t-0 lg:pl-8 lg:pt-0"><Rain onSaved={onSaved} /></div>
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
    .sort((a, b) => Number(b.trap_etl != null) - Number(a.trap_etl != null))
  const [chosen, setTarget] = useState<string | null>(null)
  const target = chosen ?? pests[0]?.id ?? ''
  const etl = pests.find((p) => p.id === target)?.trap_etl ?? null
  const [count, setCount] = useState('')
  const [traps, setTraps] = useState('3')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ text: string; tone: 'ok' | 'warn' | 'bad' } | null>(null)
  const readings = useAsync(() => api.traps(farmId!), [farmId], ['traps', farmId!].join(':'))

  // One bar per night for the last seven, for this pest only. A night with
  // two entries shows the later one; a night with none is an empty slot, so
  // the axis is the calendar and a gap reads as a gap.
  const nights = Array.from({ length: 7 }, (_, i) => isoDay(6 - i))
  const byNight = new Map<string, number>()
  for (const r of readings.data ?? []) {   // newest first from the server
    if (r.target === target && !byNight.has(r.recorded_on)) byNight.set(r.recorded_on, r.per_trap_night)
  }
  const values = nights.map((d) => byNight.get(d) ?? null)
  const top = Math.max(1, etl ?? 0, ...values.map((v) => v ?? 0)) * 1.15

  const save = async () => {
    setBusy(true)
    setMsg(null)
    try {
      const r = await api.addTrap(farmId!, { target, count: parseInt(count, 10), traps: parseInt(traps, 10), nights: 1, trap_type: 'pheromone' })
      const fired = r.fired.some((f) => f.trigger === 'trap' && f.target === target)
      setMsg(fired ? { text: `${t('level_high')} — ${t('trig_trap')}`, tone: 'warn' } : { text: t('trapRecorded'), tone: 'ok' })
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
    <div className="space-y-4">
      <Half icon={Bug} title={t('trapsShort')} />
      <label className={LABEL}>
        {t('trapPest')}
        <select className={FIELD} value={target} onChange={(e) => { setTarget(e.target.value); setMsg(null) }}>
          {pests.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>

      <figure className="rounded-[20px] bg-[#f5f7f1] px-3 pb-2.5 pt-3">
        <figcaption className="flex items-baseline justify-between gap-2 text-[13px] text-soil-dark/70">
          <span>{t('trapLast7')}</span>
          {etl != null && <span className="font-medium text-ember">{t('trapAction').replace('{n}', String(etl))}</span>}
        </figcaption>
        <div className="relative mt-2 h-24">
          {etl != null && (
            <div className="absolute inset-x-0 border-t-2 border-dashed border-ember/60" style={{ bottom: `${(etl / top) * 100}%` }} aria-hidden />
          )}
          <div className="absolute inset-0 flex items-end gap-1.5">
            {values.map((v, i) => {
              const over = v != null && etl != null && v >= etl
              return (
                <div key={nights[i]} className="flex h-full flex-1 flex-col items-center justify-end">
                  {v != null && <span className={`mb-0.5 text-[12px] font-semibold tabular-nums ${over ? 'text-ember' : 'text-soil-dark/80'}`}>{v}</span>}
                  {v != null
                    ? <span className={`w-full max-w-[28px] rounded-t-md ${over ? 'bg-ember' : 'bg-[#4b8b3b]/75'}`} style={{ height: `${Math.max(4, (v / top) * 100)}%` }} />
                    : <span className="mb-1 h-1.5 w-1.5 rounded-full bg-soil-dark/20" aria-hidden />}
                </div>
              )
            })}
          </div>
        </div>
        <div className="mt-1.5 flex gap-1.5 text-center text-[11px] leading-tight text-soil-dark/65">
          {nights.map((d) => <span key={d} className="flex-1"><span className="block font-semibold text-soil-dark/80">{dayNum(d)}</span>{weekday(d, lang)}</span>)}
        </div>
      </figure>
      {etl == null && pests.length > 0 && <p className="text-[13px] text-soil-dark/70">{t('trapNoEtl')}</p>}

      <div className="grid grid-cols-2 gap-3">
        <label className={LABEL}>
          {t('mothsCaught')}
          <input className={FIELD} type="number" inputMode="numeric" min="0" placeholder="0" value={count} onChange={(e) => setCount(e.target.value)} />
        </label>
        <label className={LABEL}>
          {t('trapCount')}
          <input className={FIELD} type="number" inputMode="numeric" min="1" value={traps} onChange={(e) => setTraps(e.target.value)} />
        </label>
      </div>
      <button onClick={save} disabled={busy || count === '' || !target || Number(traps) < 1} className={PRIMARY}>
        {busy && <Loader2 className="h-5 w-5 animate-spin" />}
        {t('record')}
      </button>
      {msg && (
        <p role={msg.tone === 'bad' ? 'alert' : 'status'}
          className={`text-center text-[15px] font-medium ${msg.tone === 'ok' ? 'text-leaf-deep' : 'text-ember'}`}>{msg.text}</p>
      )}
    </div>
  )
}

const RAIN_PICKS = [0, 5, 10, 25, 50]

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
    setBusy(true)
    setMsg(null)
    // Only the boxes that were filled: an empty one is "not read", and must not
    // reach the server as a value that clears what a sensor already gave.
    const reading: Record<string, unknown> = { on: isoDay(back) }
    for (const [k, v] of [['rain_mm', rain], ['t_min', tmin], ['t_max', tmax], ['rh_max', rh]] as const) {
      if (v !== '') reading[k] = Number(v)
    }
    try {
      await api.addSensor(farmId!, [reading])
      await api.runRisk(farmId!)
      setMsg({ text: t('readingSaved'), ok: true })
      setRain(''); setTmin(''); setTmax(''); setRh('')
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
          <input className={`${FIELD} !mt-0 !w-24`} type="number" inputMode="decimal" min="0" placeholder="mm"
            aria-label={t('rainMm')} value={rain} onChange={(e) => setRain(e.target.value)} />
        </div>
      </div>
      <div className="rounded-[20px] bg-[#f8f6f0] p-3">
        <p className="text-[13px] font-medium text-soil-dark/70">{t('sensorOptional')}</p>
        <div className="mt-1 grid grid-cols-3 items-end gap-2">
          <label className={LABEL}>{t('sensorTmin')}<input className={FIELD} type="number" inputMode="decimal" value={tmin} onChange={(e) => setTmin(e.target.value)} /></label>
          <label className={LABEL}>{t('sensorTmax')}<input className={FIELD} type="number" inputMode="decimal" value={tmax} onChange={(e) => setTmax(e.target.value)} /></label>
          <label className={LABEL}>{t('sensorRh')}<input className={FIELD} type="number" inputMode="decimal" min="0" max="100" value={rh} onChange={(e) => setRh(e.target.value)} /></label>
        </div>
      </div>
      <button onClick={save} disabled={busy || empty} className={PRIMARY}>
        {busy && <Loader2 className="h-5 w-5 animate-spin" />}
        {t('saveReading')}
      </button>
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={`text-center text-[15px] font-medium ${msg.ok ? 'text-leaf-deep' : 'text-ember'}`}>{msg.text}</p>}
      {recent.data && recent.data.length > 0 && (
        <div>
          <p className="text-[13px] text-soil-dark/70">{t('recentReadings')}</p>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">
            {recent.data.map((r) => (
              <li key={r.on} className="rounded-full bg-[#eef4f8] px-3 py-1 text-[13px] text-[#1f4a63]">
                <span className="font-semibold">{weekday(r.on, lang)} {dayNum(r.on)}</span>
                {r.rain_mm != null && <> · {r.rain_mm} mm</>}
                {r.t_min != null && r.t_max != null && <> · {r.t_min}–{r.t_max}°C</>}
                {r.rh_max != null && <> · {r.rh_max}%</>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
