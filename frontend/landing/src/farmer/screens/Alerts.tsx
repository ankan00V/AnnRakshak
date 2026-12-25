// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { CalendarCheck, CheckCircle2, Copy, Loader2, Plus, Radio, ShieldCheck, TriangleAlert } from 'lucide-react'
import type { FarmDevice } from '../../api/types'
import { api } from '../../api/client'
import { useAsync } from '../../lib/hooks'
import { dateLocale } from '../../lib/i18n'
import { AlertsSkeleton } from '../components/Skeletons'
import AlertCard from '../components/AlertCard'
import FieldReadings from '../components/FieldReadings'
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
  const [weekAgo] = useState(() => isoDay(new Date(Date.now() - 7 * 864e5)))

  if ((alerts.loading && !alerts.data) || (home.loading && !home.data)) return <AlertsSkeleton />
  // The checks this phone kept are what a farmer with no signal came here for,
  // so the error only takes the screen when there is nothing kept to take it from.
  if (alerts.error && !alerts.data) return <FarmerError error={alerts.error} onRetry={alerts.reload} />
  const crop = home.data?.farm.crop ?? ''
  const open = alerts.data!.filter((a) => (a.outcome === null || a.outcome === 'snoozed') && !answered.includes(a.id))
  const done = alerts.data!.filter((a) => a.outcome === 'nothing_found' || a.outcome === 'found')
  // This week's answers by name; the rest of the season as one line, so the
  // list stays a glance however long the season runs.
  const thisWeek = done.filter((a) => a.issued_on >= weekAgo)
  const earlier = done.filter((a) => a.issued_on < weekAgo)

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
              write to it: no key can be given to a device there. */}
          {!readOnly && <DevicePanel />}

          {done.length > 0 && (
            <section className={`${PANEL} p-5`}>
              <PanelHead icon={CheckCircle2} title={t('answeredWeek')} />
              {thisWeek.length > 0 ? (
                <ul className="mt-3 divide-y divide-soil-dark/[0.07]">
                  {thisWeek.map((a) => (
                    <li key={a.id} className="flex items-center gap-3 py-2.5 text-[15px]">
                      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${a.outcome === 'found' ? 'bg-ember' : 'bg-[#4b8b3b]'}`} aria-hidden />
                      <span className="min-w-0 flex-1 truncate">{a.name}</span>
                      <span className="shrink-0 text-[13px] text-soil-dark/70">{a.outcome === 'found' ? t('foundIt') : t('nothingFound')}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="mt-3 text-[15px] text-soil-dark/70">{t('answeredNoneWeek')}</p>}
              {earlier.length > 0 && (
                <p className="mt-3 rounded-2xl bg-[#f5f7f1] px-4 py-2.5 text-[14px] text-soil-dark/80">
                  {t('answeredEarlier').replace('{n}', String(earlier.length))
                    .replace('{f}', String(earlier.filter((a) => a.outcome === 'found').length))}
                </p>
              )}
            </section>
          )}
        </aside>
      </div>
      {/* Full width: traps and rain side by side need more room than either
          column has. The shared demo field belongs to nobody, so the server
          refuses every write to it: offering these forms there is offering work
          that cannot land. */}
      {!readOnly && <FieldReadings key={farmId} crop={crop} onSaved={alerts.reload} />}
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
