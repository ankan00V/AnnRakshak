// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { CalendarCheck, CheckCircle2, ShieldCheck } from 'lucide-react'
import { api } from '../../api/client'
import { useAsync } from '../../lib/hooks'
import { ErrorBox } from '../../ui/kit'
import { AlertsSkeleton } from '../components/Skeletons'
import AlertCard from '../components/AlertCard'
import FieldReadings from '../components/FieldReadings'
import LastKnown from '../components/LastKnown'
import { useReadOnlyFarm } from '../components/DemoNotice'
import { NoticeInbox, NotifySettings } from '../components/NotifyPanels'
import { useFarmer } from '../FarmerContext'
import { PANEL } from '../tokens'
import { PanelHead } from '../ui'


export default function Alerts() {
  const { farmId, lang, t } = useFarmer()
  const readOnly = useReadOnlyFarm() !== null
  const home = useAsync(() => api.home(farmId!, lang), [farmId, lang], ['home', farmId!, lang].join(':'))
  const alerts = useAsync(() => api.alerts(farmId!, lang), [farmId, lang], ['alerts', farmId!, lang].join(':'))
  // Checks answered here leave the list at once; the reload confirms it behind them.
  const [answered, setAnswered] = useState<number[]>([])

  if ((alerts.loading && !alerts.data) || (home.loading && !home.data)) return <AlertsSkeleton />
  // The checks this phone kept are what a farmer with no signal came here for,
  // so the error only takes the screen when there is nothing kept to take it from.
  if (alerts.error && !alerts.data) return <ErrorBox offlineLabel={t('offline')} error={alerts.error} onRetry={alerts.reload} retryLabel={t('retry')} />
  const crop = home.data?.farm.crop ?? ''
  const open = alerts.data!.filter((a) => (a.outcome === null || a.outcome === 'snoozed') && !answered.includes(a.id))
  const done = alerts.data!.filter((a) => a.outcome === 'nothing_found' || a.outcome === 'found')
  // This week's answers by name; the rest of the season as one line, so the
  // list stays a glance however long the season runs.
  const weekAgo = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10)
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
      {!readOnly && crop && <FieldReadings crop={crop} onSaved={alerts.reload} />}
    </div>
  )
}
