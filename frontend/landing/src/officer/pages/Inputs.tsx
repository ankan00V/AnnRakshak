// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { CalendarClock, Download, Package, Sprout } from 'lucide-react'
import { api } from '../../api/client'
import type { IndentRow } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { Card } from '../../ui/kit'
import { OError, useOT } from '../lang'
import { orderLine, quantity } from '../indent'
import { CardHead, DemandCard, PageHead, PanelBone } from '../panels'

/** Procurement. Tricho-cards are reared to order on a 45-day lead, so the week
 *  a pest starts rising is the week to indent — not the week damage shows. */
export default function Inputs() {
  const { t, lang } = useOT()
  const indent = useAsync(() => api.indent(lang), [lang])
  const baseline = useAsync(() => api.pesticideBaseline(), [])
  const later = (indent.data ?? []).filter((r) => r.next_season.length > 0)

  return (
    <>
      <PageHead title={t('offInputs')} purpose={t('offInputsPurpose')}>
        <a href={`/api/officials/indent?fmt=csv&lang=${lang}`} download
          className="flex min-h-[44px] items-center gap-2 rounded-full bg-white px-5 text-[15px] font-semibold shadow-sm ring-1 ring-soil-dark/10 hover:bg-[#f8f6f0]">
          <Download className="h-4 w-4" aria-hidden /> {t('offIndentCsv')}
        </a>
      </PageHead>
      <Card className="p-5 lg:p-6">
      <CardHead icon={Package} title={t('offInputsTitle')} sub={t('offInputsSub')} />

      {indent.error && <div className="mt-3"><OError error={indent.error} onRetry={indent.reload} /></div>}
      {!indent.data ? <div className="mt-4"><PanelBone rows={6} /></div>
        : indent.data.length === 0 ? (
          <p className="mt-4 rounded-2xl bg-[#f8f6f0] p-4 text-[14px] text-soil-dark/80">{t('offNothingToOrder')}</p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-[14px]">
              <thead className="text-left text-[13px] text-soil-dark/75">
                <tr className="border-b border-soil-dark/10">
                  <th className="py-2.5 pr-4 font-semibold">{t('offProblem')}</th>
                  <th className="py-2.5 pr-4 font-semibold">{t('offFarms')}</th>
                  <th className="py-2.5 pr-4 font-semibold">{t('offArea')}</th>
                  <th className="py-2.5 pr-4 font-semibold">{t('offDistricts')}</th>
                  <th className="py-2.5 font-semibold">{t('offWhatToStock')}</th>
                </tr>
              </thead>
              <tbody>
                {indent.data.map((r) => (
                  <tr key={r.target} className="border-b border-soil-dark/[0.07] align-top last:border-0">
                    <td className="py-3.5 pr-4">
                      <span className="font-semibold">{r.name}</span>
                      <span className="block text-[12px] text-soil-dark/70">
                        {t(`crop_${r.crop}`)}{r.high > 0 ? ` · ${t('offHighRiskFarms', { n: r.high })}` : ''}
                      </span>
                    </td>
                    <td className="py-3.5 pr-4 tabular-nums">{r.farms}</td>
                    <td className="py-3.5 pr-4 tabular-nums whitespace-nowrap">
                      {r.acres} {t('offAcres')}
                      <span className="block text-[12px] text-soil-dark/70">{r.hectares} ha</span>
                    </td>
                    <td className="py-3.5 pr-4 text-[13px] text-soil-dark/70">{r.districts.join(', ')}</td>
                    <td className="py-3.5"><Stock r={r} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Seed for the next sowing is real stock, but ordering it this week
          for a pest in today's crop helps nobody. Kept apart, not lost. */}
      {later.length > 0 && (
        <Card className="p-5 lg:p-6">
          <CardHead icon={Sprout} title={t('offNextSeason')} sub={t('offNextSeasonSub')} />
          <ul className="mt-4 grid gap-2 md:grid-cols-2">
            {later.map((r) => (
              <li key={r.target} className="rounded-2xl bg-[#f8f6f0] p-4 text-[13px]">
                <p className="text-[14px] font-semibold">{r.name} <span className="font-normal text-soil-dark/70">· {t(`crop_${r.crop}`)}</span></p>
                <ul className="mt-1.5 space-y-1">
                  {r.next_season.map((n) => (
                    <li key={n.input}>
                      <span className="mr-1.5 rounded-full bg-white px-2 py-0.5 text-[12px] text-soil-dark/75 ring-1 ring-soil-dark/10">
                        {t(n.kind === 'variety' ? 'offResistantVariety' : 'offSeedTreatment')}
                      </span>
                      {n.input}{n.institute ? <span className="text-soil-dark/70"> · {n.institute}</span> : null}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {baseline.data?.available && <DemandCard p={baseline.data} />}
    </>
  )
}

function Stock({ r }: { r: IndentRow }) {
  const { t, date } = useOT()
  // A dash here would read as "nothing to stock", which for rice blast is not
  // what it means. Where the ICAR catalogue is silent, the problem's own
  // advice ladder already says what the biological step is — and that is what
  // the office would be buying.
  // Stocking these would hand the farmer a product his own spray check
  // refuses: not on the register for this crop and problem. Said with the
  // reason, struck through, so the office sees it was weighed and left out.
  const withheld = (r.withheld ?? []).length > 0 && (
    <ul className="mb-2 space-y-1">
      {r.withheld!.map((w) => (
        <li key={w.input} className="text-[12px] text-[#9a2f17]">
          <span className="font-semibold line-through decoration-1">{w.input}</span> · {w.why}
        </li>
      ))}
    </ul>
  )
  if (r.suggested.length === 0) {
    return (
      <>
        {withheld}
        {r.biological ? (
          <div className="text-[13px]">
            <span className="text-soil-dark/70">{t('offBiologicalStep')}</span>
            <p className="mt-0.5 text-soil-dark/80">{r.biological}</p>
          </div>
        ) : <span className="text-[13px] text-soil-dark/70">{t('offNothingForThis')}</span>}
      </>
    )
  }
  return (
    <>
    {withheld}
    <ul className="space-y-2">
      {r.suggested.map((s) => {
        const when = orderLine(s, t, (iso) => date(iso))
        return (
          <li key={s.input} className="text-[13px]">
            <span className="font-medium">{s.input}</span>
            <span className="ml-1.5 font-semibold tabular-nums">{quantity(s, t)}</span>
            {s.institute && <span className="text-soil-dark/70"> · {s.institute}</span>}
            {when && (
              <span className="mt-1 flex w-fit items-center gap-1.5 rounded-full bg-[#fbe5bd] px-2.5 py-0.5 text-[12px] font-semibold text-[#7a4f12]">
                <CalendarClock className="h-3.5 w-3.5" aria-hidden /> {when}
              </span>
            )}
          </li>
        )
      })}
    </ul>
    </>
  )
}
