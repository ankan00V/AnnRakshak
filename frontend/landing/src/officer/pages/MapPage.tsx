// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import type { Hotspots } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { Card } from '../../ui/kit'
import HotspotMap, { STATUS_COLOR, type MapLayers } from '../HotspotMap'
import { OError, useOT } from '../lang'
import { DistrictTable, Legend, MapSkeleton, PageHead, PanelBone } from '../panels'

const CROPS = ['rice', 'maize', 'cotton', 'soybean']
/** A week, a fortnight, the 45 days the map always showed, and a season. */
export const PERIODS = [7, 14, 45, 120] as const
const DEFAULT_DAYS = 45

/** Where the problems are, narrowed the way an officer asks it: "fall
 *  armyworm in maize this fortnight". The map had one fixed view — every case
 *  of every crop for 45 days, one pin each — so that question had no answer,
 *  and a busy district became a cloud of overlapping pins. The filters live
 *  in the URL, so a narrowed map can be sent to a colleague. */
export default function MapPage() {
  const { t, lang } = useOT()
  const [params, setParams] = useSearchParams()
  const crop = params.get('crop') ?? ''
  const target = params.get('target') ?? ''
  const asked = Number(params.get('days'))
  const days = (PERIODS as readonly number[]).includes(asked) ? asked : DEFAULT_DAYS

  const set = (k: string, v: string | null) => {
    const next = new URLSearchParams(params)
    if (v === null || v === '') next.delete(k)
    else next.set(k, v)
    // A problem belongs to one crop: changing the crop clears it.
    if (k === 'crop') next.delete('target')
    setParams(next, { replace: true })
  }

  const hotspots = useAsync(() => api.hotspots({ days, crop, target, lang }), [days, crop, target, lang])
  const problems = useAsync(() => (crop ? api.targets(lang, crop) : Promise.resolve([])), [crop, lang])
  const summary = useAsync(() => api.summary(lang), [lang], 'summary')
  const [layers, setLayers] = useState<MapLayers>({ cases: true, alerts: true, radius: true, density: false })
  const km = hotspots.data?.radius_km ?? 5

  const LAYERS: [keyof MapLayers, string][] = [
    ['cases', t('offLayerCases')], ['density', t('offLayerDensity')],
    ['alerts', t('offLayerAlerts')], ['radius', t('offLayerRadius', { km })],
  ]
  const field = 'min-h-[44px] rounded-2xl bg-white px-3.5 text-[14px] ring-1 ring-soil-dark/10 focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'

  return (
    <>
      <PageHead title={t('offMap')} purpose={t('offMapPurpose')}>
        <div className="flex flex-wrap gap-1 rounded-full bg-white p-1 shadow-sm ring-1 ring-soil-dark/10" role="group" aria-label={t('offMapLayers')}>
          {LAYERS.map(([k, l]) => (
            <button key={k} onClick={() => setLayers((s) => ({ ...s, [k]: !s[k] }))} aria-pressed={layers[k]}
              className={`min-h-[40px] rounded-full px-4 text-[14px] font-semibold transition-colors ${
                layers[k] ? 'bg-[#1d4a2c] text-white' : 'text-soil-dark/70 hover:text-soil-dark'}`}>
              {l}
            </button>
          ))}
        </div>
      </PageHead>

      <div className="flex flex-wrap items-center gap-2">
        <select value={crop} onChange={(e) => set('crop', e.target.value)} aria-label={t('offCrop')} className={field}>
          <option value="">{t('offEveryCrop')}</option>
          {CROPS.map((c) => <option key={c} value={c}>{t(`crop_${c}`)}</option>)}
        </select>
        <select value={target} onChange={(e) => set('target', e.target.value)} aria-label={t('offProblem')}
          disabled={!crop} title={crop ? undefined : t('offPickCropFirst')} className={`${field} disabled:opacity-60`}>
          <option value="">{crop ? t('offEveryProblem') : t('offPickCropFirst')}</option>
          {(problems.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <div className="flex flex-wrap gap-1 rounded-[22px] bg-white p-1 ring-1 ring-soil-dark/10" role="group" aria-label={t('offPeriod')}>
          {PERIODS.map((d) => (
            <button key={d} onClick={() => set('days', d === DEFAULT_DAYS ? null : String(d))} aria-pressed={days === d}
              className={`min-h-[36px] rounded-full px-3.5 text-[14px] font-medium transition-colors ${
                days === d ? 'bg-[#e3efd9] text-leaf-deep' : 'text-soil-dark/70 hover:text-soil-dark'}`}>
              {t('offLastDays', { n: d })}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card className="flex flex-col p-2">
          <div className="h-[460px] overflow-hidden rounded-[18px] lg:h-[560px]">
            {hotspots.error ? <OError error={hotspots.error} onRetry={hotspots.reload} />
              : hotspots.data ? <HotspotMap data={hotspots.data} layers={layers} /> : <MapSkeleton />}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1.5 px-3 py-3 text-[13px] text-soil-dark/80">
            <Legend color={STATUS_COLOR.confirmed} label={t('offLegendConfirmed')} />
            <Legend color={STATUS_COLOR.awaiting_expert} label={t('offLegendAwaiting')} />
            <Legend color={STATUS_COLOR.suspected} label={t('offLegendSuspected')} />
            <Legend color={STATUS_COLOR.other} label={t('offLegendOther')} />
            <Legend color="#c8862d" label={t('offLegendAlert')} hollow />
          </div>
          {/* The landing page promised hotspots "from confirmed cases only"
              while the map drew AI guesses too. What is true, said here. */}
          <p className="px-3 pb-3 text-[12px] leading-relaxed text-soil-dark/70">{t('offRingNote', { km })}</p>
        </Card>
        {hotspots.data ? <Overview h={hotspots.data} /> : !hotspots.error && <PanelBone rows={6} />}
      </div>

      {summary.data ? <DistrictTable s={summary.data} /> : !summary.error && <PanelBone rows={8} />}
    </>
  )
}

/** What the map shows, counted: the cases by how settled they are, and the
 *  week's alerts by how loud. */
function Overview({ h }: { h: Hotspots }) {
  const { t } = useOT()
  const by = (s: string) => h.points.filter((p) => p.status === s).length
  const lvl = (l: string) => h.active_alerts.filter((a) => a.level === l).length
  const line = (dot: string, n: number, label: string) => (
    <li className="flex items-center gap-3 rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5">
      <span className="h-3 w-3 shrink-0 rounded-full" style={{ background: dot }} aria-hidden />
      <span className="w-8 text-[20px] font-semibold tabular-nums">{n}</span>
      <span className="text-[14px] text-soil-dark/80">{label}</span>
    </li>
  )
  return (
    <Card className="p-5">
      <h2 className="text-[20px] font-semibold tracking-tight">{t('offMapOverview')}</h2>
      <p className="mt-3 flex items-baseline gap-2">
        <span className="text-[34px] font-semibold leading-none tabular-nums">{h.points.length}</span>
        <span className="text-[15px] text-soil-dark/75">{t('offCasesOnMap', { n: h.days ?? DEFAULT_DAYS })}</span>
      </p>
      <ul className="mt-3 space-y-2">
        {line(STATUS_COLOR.confirmed, by('confirmed'), t('offLegendConfirmed'))}
        {line(STATUS_COLOR.awaiting_expert, by('awaiting_expert'), t('offLegendAwaiting'))}
        {line(STATUS_COLOR.suspected, by('suspected'), t('offLegendSuspected'))}
        {by('other') > 0 && line(STATUS_COLOR.other, by('other'), t('offLegendOther'))}
      </ul>
      <h3 className="mt-5 text-[15px] font-semibold">{t('offAlertsThisWeek', { n: h.active_alerts.length })}</h3>
      <ul className="mt-2 space-y-2">
        {line('#b5381c', lvl('high'), t('offRiskHigh'))}
        {line('#d29a3a', lvl('medium'), t('offRiskMedium'))}
        {line('#4b8b3b', lvl('low'), t('offRiskLow'))}
      </ul>
    </Card>
  )
}
