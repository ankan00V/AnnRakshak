import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Bug, CalendarCheck, CheckCircle2, ChevronDown, Copy, Cpu, Loader2, Plus, Radio, ShieldCheck, TriangleAlert } from 'lucide-react'
import type { FarmDevice, TargetView } from '../../api/types'
import { api } from '../../api/client'
import { useAsync } from '../../lib/hooks'
import { atLevelNotYet, nightsNeeded, trapRuleLabel } from '../../lib/traps'
import { dateLocale } from '../../lib/i18n'
import { AlertsSkeleton } from '../components/Skeletons'
import AlertCard from '../components/AlertCard'
import LastKnown from '../components/LastKnown'
import { useReadOnlyFarm } from '../components/DemoNotice'
import { NoticeInbox, NotifySettings } from '../components/NotifyPanels'
import { useFarmer } from '../FarmerContext'
import { useHome } from '../useHome'
import { FIELD, LABEL, PANEL, PRIMARY } from '../tokens'
import { FarmerError, PanelHead } from '../ui'
import { isoDay } from '../../lib/dates'


export default function Alerts() {
  const { farmId, lang, t } = useFarmer()
  const readOnly = useReadOnlyFarm() !== null
  const home = useHome()
  const alerts = useAsync(() => api.alerts(farmId!, lang), [farmId, lang], ['alerts', farmId!, lang].join(':'))
  // Checks answered here leave the list at once; the reload confirms it behind them.
  const [answered, setAnswered] = useState<number[]>([])

  if ((alerts.loading && !alerts.data) || (home.loading && !home.data)) return <AlertsSkeleton />
  // The checks this phone kept are what a farmer with no signal came here for,
  // so the error only takes the screen when there is nothing kept to take it from.
  if (alerts.error && !alerts.data) return <FarmerError error={alerts.error} onRetry={alerts.reload} />
  const crop = home.data?.farm.crop ?? ''
  const open = alerts.data!.filter((a) => (a.outcome === null || a.outcome === 'snoozed') && !answered.includes(a.id))
  const done = alerts.data!.filter((a) => a.outcome === 'nothing_found' || a.outcome === 'found')

  return (
    <div className="space-y-6">
      {alerts.error && <LastKnown at={alerts.savedAt} onRetry={alerts.reload} />}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_380px] xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="min-w-0 space-y-6">
          <section className={`${PANEL} p-5 lg:p-6`}>
            <PanelHead icon={CalendarCheck} title={t('todayChecks')} sub={t('todayChecksSub')} />
            {open.length === 0 ? (
              <p className="mt-4 flex items-center gap-3 rounded-[20px] bg-[#f1f6ec] p-4 text-[15px] text-soil-dark/85">
                <ShieldCheck className="h-6 w-6 shrink-0 text-[#4b8b3b]" aria-hidden /> {t('noChecks')}
              </p>
            ) : (
              // On a phone the cards take the panel's padding back, so the text is not three boxes deep.
              <div className="-mx-3 mt-4 space-y-3 sm:mx-0">
                {open.map((a) => <AlertCard key={a.id} alert={a} onDone={(o) => {
                  if (o !== 'snoozed') setAnswered((x) => [...x, a.id])
                  alerts.reload()
                }} />)}
              </div>
            )}
          </section>
          <NoticeInbox />
        </div>

        <aside className="min-w-0 space-y-6">
          <NotifySettings />
          {/* The shared demo field belongs to nobody, so the server refuses every
              write to it. Offering these two forms there is offering a farmer work
              that cannot land — the other write surfaces already say so instead. */}
          {!readOnly && (
            <>
              {crop && <TrapForm crop={crop} onSaved={alerts.reload} />}
              <SensorForm onSaved={alerts.reload} />
              <DevicePanel />
            </>
          )}

          {done.length > 0 && (
            <section className={`${PANEL} p-5`}>
              <PanelHead icon={CheckCircle2} title={t('answered')} />
              <ul className="mt-3 divide-y divide-soil-dark/[0.07]">
                {done.map((a) => (
                  <li key={a.id} className="flex items-center gap-3 py-2.5 text-[15px]">
                    <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${a.outcome === 'found' ? 'bg-ember' : 'bg-[#4b8b3b]'}`} aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{a.name}</span>
                    <span className="shrink-0 text-[13px] text-soil-dark/70">{a.outcome === 'found' ? t('foundIt') : t('nothingFound')}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </div>
    </div>
  )
}

/** The traps and probes posting to this field by themselves.
 *
 *  Most farmers will never open this; the officer who hangs the trap and the
 *  farmer who buys a probe both need it, and a key that posts readings into
 *  somebody's field has to be revocable by the person whose field it is. So it
 *  is one row per device — a green dot for one that is speaking, amber
 *  for one that has gone quiet, grey for one that was stopped — and the key itself is shown once, on the row that
 *  just made it, because that is the only time it exists. */
function DevicePanel() {
  const { farmId, lang, t } = useFarmer()
  const devices = useAsync(() => api.devices(farmId!), [farmId], ['devices', farmId!].join(':'))
  const [adding, setAdding] = useState(false)
  const [label, setLabel] = useState('')
  const [kind, setKind] = useState<FarmDevice['kind']>('sensor')
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [fresh, setFresh] = useState<FarmDevice | null>(null)
  const [copied, setCopied] = useState(false)

  const add = async () => {
    setBusy(true)
    setFailed(false)
    try {
      setFresh(await api.addDevice(farmId!, label.trim(), kind))
      setLabel('')
      setAdding(false)
      devices.reload()
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  const stop = async (id: number) => {
    setFailed(false)
    try {
      await api.revokeDevice(farmId!, id)
      if (fresh?.id === id) setFresh(null)
      devices.reload()
    } catch {
      setFailed(true)  // a key the farmer believes is stopped must really be stopped
    }
  }

  // "Copied" only when it was: the key is never shown again, and an old browser
  // or a plain-http page has no clipboard to put it on.
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(fresh!.token!)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const rows = devices.data ?? []
  return (
    <section className={`${PANEL} space-y-4 p-5`}>
      <PanelHead icon={Radio} title={t('devicesTitle')} sub={t('devicesSub')} />
      {rows.length === 0 && !adding && <p className="text-[15px] text-soil-dark/75">{t('deviceNone')}</p>}
      {rows.length > 0 && (
        <ul className="divide-y divide-soil-dark/[0.07]">
          {rows.map((d) => (
            <li key={d.id} className="flex items-center gap-3 py-3">
              <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${d.revoked ? 'bg-soil-dark/25' : d.quiet ? 'bg-ochre' : 'bg-[#4b8b3b]'}`} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className={`block truncate text-[15px] font-semibold ${d.revoked ? 'text-soil-dark/70 line-through' : ''}`}>{d.label}</span>
                {/* In words: a dot that turned from green to amber is not seen in
                    sunlight, and a flat battery looks like a night with no moths. */}
                {!d.revoked && d.quiet && d.last_seen_at && (
                  <span className="flex items-start gap-1.5 text-[15px] font-semibold text-[#9a6210]">
                    <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden /> {t('deviceStopped')}
                  </span>
                )}
                <span className="block text-[13px] text-soil-dark/70">
                  {d.revoked ? t('deviceRevoked')
                    : d.last_seen_at
                      ? `${t('deviceReadings').replace('{n}', String(d.readings))} · ${t('deviceLastSeen').replace('{when}', new Date(d.last_seen_at).toLocaleDateString(dateLocale(lang), { day: 'numeric', month: 'short' }))}`
                      : t('deviceQuiet')}
                </span>
                {d.by_officer && d.added_by && (
                  <span className="block text-[13px] text-soil-dark/70">{t('deviceAddedBy').replace('{name}', d.added_by)}</span>
                )}
              </span>
              {!d.revoked && (
                <button onClick={() => stop(d.id)}
                  className="shrink-0 rounded-full px-3 py-2 text-[14px] font-medium text-ember hover:bg-ember/10">
                  {t('deviceRevoke')}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {fresh?.token && (
        <div className="rounded-[20px] bg-[#fdf5e6] p-4">
          <p className="text-[14px] font-medium text-[#7a4f12]">{t('deviceKeyOnce')}</p>
          <code className="mt-2 block break-all rounded-xl bg-white/80 p-3 font-mono text-[13px]">{fresh.token}</code>
          <button onClick={() => void copy()}
            className="mt-2 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-full bg-[#7a4f12] px-4 text-[15px] font-semibold text-white">
            <Copy className="h-4 w-4" aria-hidden /> {copied ? t('deviceCopied') : t('deviceCopy')}
          </button>
        </div>
      )}
      {adding ? (
        <div className="space-y-3">
          <label className={LABEL}>{t('deviceLabel')}
            <input className={FIELD} value={label} placeholder={t('deviceLabelHint')}
              onChange={(e) => setLabel(e.target.value)} maxLength={60} />
          </label>
          <label className={LABEL}>{t('deviceKind')}
            <select className={FIELD} value={kind} onChange={(e) => setKind(e.target.value as FarmDevice['kind'])}>
              <option value="sensor">{t('deviceKindSensor')}</option>
              <option value="trap">{t('deviceKindTrap')}</option>
              <option value="both">{t('deviceKindBoth')}</option>
            </select>
          </label>
          <button onClick={add} disabled={busy || label.trim() === ''} className={PRIMARY}>
            {busy && <Loader2 className="h-5 w-5 animate-spin" />}
            {t('deviceAdd')}
          </button>
        </div>
      ) : (
        <button onClick={() => { setAdding(true); setCopied(false) }} className={PRIMARY}>
          <Plus className="h-5 w-5" aria-hidden /> {t('deviceAdd')}
        </button>
      )}
      {failed && <p role="alert" className="text-center text-[15px] text-ember">{t('notSaved')}</p>}
    </section>
  )
}

function TrapForm({ crop, onSaved }: { crop: string; onSaved: () => void }) {
  const { farmId, lang, t } = useFarmer()
  const kb = useAsync(() => api.targets(lang, crop), [lang, crop], ['targets', lang, crop].join(':'))
  const pests: TargetView[] = (kb.data ?? []).filter((x) => x.kind === 'pest')
    .sort((a, b) => Number(b.trap != null) - Number(a.trap != null))
  const [chosen, setTarget] = useState<string | null>(null)
  const target = chosen ?? pests[0]?.id ?? ''
  const rule = pests.find((p) => p.id === target)?.trap ?? null
  const [count, setCount] = useState('')
  const [traps, setTraps] = useState('3')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const readings = useAsync(() => api.traps(farmId!), [farmId], ['traps', farmId!].join(':'))
  // Home's "Trap count" tile lands here: the form sits below today's checks.
  const { hash } = useLocation()
  useEffect(() => {
    if (hash === '#traps') document.getElementById('traps')?.scrollIntoView({ block: 'start' })
  }, [hash, pests.length])
  // Whole numbers only, and at least one trap: an emptied box was sent as NaN
  // and the server refused it with a message the farmer could not read.
  const moths = /^\d+$/.test(count.trim()) ? parseInt(count, 10) : null
  const trapsSet = /^\d+$/.test(traps.trim()) && parseInt(traps, 10) >= 1 ? parseInt(traps, 10) : null

  const save = async () => {
    setBusy(true)
    setMsg(null)
    setFailed(false)
    try {
      if (moths === null || trapsSet === null) return
      const r = await api.addTrap(farmId!, { target, count: moths, traps: trapsSet, nights: 1, trap_type: 'pheromone' })
      const fired = r.fired.find((f) => f.trigger === 'trap' && f.target === target)
      // At a nightly level that needs more nights than this one: no alert
      // yet, and the farmer is told how many more, not just "Recorded".
      setMsg(fired
        ? rule?.per === 'arrival' ? `⚠ ${t('trapArrived')}` : `⚠ ${t('level_high')} — ${t('trig_trap')}`
        : rule == null ? t('trapNoEtl')
        : atLevelNotYet(rule, moths, trapsSet)
          ? t('trapAboveOnce').replace('{n}', String(nightsNeeded(rule))) : t('trapRecorded'))
      setCount('')
      readings.reload()
      onSaved()
    } catch {
      setFailed(true)
      setMsg(t('notSaved'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section id="traps" className={`${PANEL} scroll-mt-24 space-y-4 p-5`}>
      <PanelHead icon={Bug} title={t('trapsTitle')} sub={t('trapsSubLevel')} />
      <label className={LABEL}>
        {t('trapPest')}
        <select className={FIELD} value={target} onChange={(e) => setTarget(e.target.value)}>
          {pests.map((p) => <option key={p.id} value={p.id}>{p.name}{trapRuleLabel(p.trap, t)}</option>)}
        </select>
      </label>
      {rule == null && pests.length > 0 && <p className="text-[13px] text-soil-dark/70">{t('trapNoEtl')}</p>}
      <div className="grid grid-cols-2 gap-3">
        <label className={LABEL}>
          {t('mothsCaught')}
          <input className={FIELD} type="number" inputMode="numeric" min="0" value={count} onChange={(e) => setCount(e.target.value)} />
        </label>
        <label className={LABEL}>
          {t('trapCount')}
          <input className={FIELD} type="number" inputMode="numeric" min="1" value={traps} onChange={(e) => setTraps(e.target.value)} />
        </label>
      </div>
      <button onClick={save} disabled={busy || moths === null || trapsSet === null} className={PRIMARY}>
        {busy && <Loader2 className="h-5 w-5 animate-spin" />}
        {t('record')}
      </button>
      {msg && <p role={failed ? 'alert' : 'status'} className={`text-center text-[15px] font-medium ${failed ? 'text-ember' : 'text-leaf-deep'}`}>{msg}</p>}
      {readings.data && readings.data.length > 0 && (
        <div className="flex h-20 items-end gap-1.5 rounded-[20px] bg-[#f5f7f1] px-3 pb-2 pt-3">
          {readings.data.slice(0, 10).reverse().map((r) => {
            const rowEtl = pests.find((p) => p.id === r.target)?.trap_etl
            const over = rowEtl != null && r.per_trap_night >= rowEtl
            return (
              <div key={r.id} className="flex-1 flex flex-col items-center gap-0.5" title={`${r.recorded_on}: ${r.per_trap_night} ${t('perTrapNight')}`}>
                <span className={`w-full rounded-t-md ${over ? 'bg-ember' : 'bg-[#4b8b3b]/70'}`} style={{ height: `${Math.min(44, Math.max(3, r.per_trap_night * 3))}px` }} />
                <span className="text-[13px] tabular-nums text-soil-dark/75">{r.per_trap_night}</span>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

/** In-field sensor or a farmer's own gauge, typed in by hand: overrides the
 *  regional forecast for that day in the risk engine.
 *
 *  A device posts the same readings by itself and does not come through here —
 *  it has a key of its own (POST /api/device/sensor, docs/INTEGRATIONS.md).
 *  This comment used to claim that IoT devices posted to this endpoint, with
 *  the farmer's browser cookie, which nothing could have done. */
function SensorForm({ onSaved }: { onSaved: () => void }) {
  const { farmId, t } = useFarmer()
  const [open, setOpen] = useState(false)
  const [rh, setRh] = useState('')
  const [tmin, setTmin] = useState('')
  const [tmax, setTmax] = useState('')
  const [rain, setRain] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [failed, setFailed] = useState(false)
  const num = (v: string) => (v === '' ? null : Number(v))
  const save = async () => {
    setBusy(true)
    setFailed(false)
    try {
      await api.addSensor(farmId!, [{ on: isoDay(), rh_max: num(rh), t_min: num(tmin), t_max: num(tmax), rain_mm: num(rain) }])
      await api.runRisk(farmId!)
      setDone(true)
      onSaved()
    } catch {
      // setDone stays false, so the form is still there to try again with.
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className={`${PANEL} p-5`}>
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} className="w-full text-left">
        <PanelHead icon={Cpu} title={t('sensorTitle')} sub={t('sensorSub')}
          action={<ChevronDown className={`mt-2 h-5 w-5 shrink-0 text-soil-dark/60 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />} />
      </button>
      {open && (
        <div className="mt-4 space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <label className={LABEL}>{t('sensorRh')}<input className={FIELD} type="number" inputMode="decimal" value={rh} onChange={(e) => setRh(e.target.value)} /></label>
            <label className={LABEL}>{t('sensorRain')}<input className={FIELD} type="number" inputMode="decimal" value={rain} onChange={(e) => setRain(e.target.value)} /></label>
            <label className={LABEL}>{t('sensorTmin')}<input className={FIELD} type="number" inputMode="decimal" value={tmin} onChange={(e) => setTmin(e.target.value)} /></label>
            <label className={LABEL}>{t('sensorTmax')}<input className={FIELD} type="number" inputMode="decimal" value={tmax} onChange={(e) => setTmax(e.target.value)} /></label>
          </div>
          <button onClick={save} disabled={busy || (rh === '' && tmin === '' && tmax === '' && rain === '')} className={PRIMARY}>
            {busy && <Loader2 className="h-5 w-5 animate-spin" />}
            {t('record')}
          </button>
          {done && <p role="status" className="text-center text-[15px] text-leaf-deep">{t('trapRecorded')}</p>}
          {failed && <p role="alert" className="text-center text-[15px] text-ember">{t('notSaved')}</p>}
        </div>
      )}
    </section>
  )
}
