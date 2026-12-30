// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { HelpCircle } from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '../../api/client'
import type { Gaps as GapsData } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { Card, Pill } from '../../ui/kit'
import {
  AccuracyPanel, CardHead, GatePanel, KccPanel, labelName, ModelPanel, PageHead, Panel, PanelBone,
  PesticidePanel, SprayedPanel,
} from '../panels'
import { OError, useOT } from '../lang'

/** How the system is doing, and — the part that decides what gets built next —
 *  what officers keep seeing that the model has no name for.
 *
 *  Read top to bottom it answers three questions in order: how good is the
 *  model on photographs it has never seen; what happened to the photographs
 *  farmers actually sent; and where it is weak in the field, which is where the
 *  next training round goes. The two outside measures — what farmers ring the
 *  call centre about, and how much the state sprays — close the page, because
 *  they are the check on whether any of it is working. */
export default function ModelGaps() {
  const { t, lang } = useOT()
  const summary = useAsync(() => api.summary(lang), [lang], 'summary')
  const model = useAsync(() => api.modelCard(), [])
  const gaps = useAsync(() => api.gaps(), [])
  const kcc = useAsync(() => api.kcc(), [])
  const spray = useAsync(() => api.pesticideBaseline(), [])

  return (
    <>
      <PageHead title={t('offModelGaps')} purpose={t('offModelGapsPurpose')} />

      <div className="grid gap-5 lg:grid-cols-12 lg:items-stretch">
        <div className="lg:col-span-7"><Panel q={model} rows={7}>{(m) => <ModelPanel m={m} />}</Panel></div>
        <div className="lg:col-span-5"><Panel q={summary} rows={7}>{(s) => <GatePanel s={s} />}</Panel></div>
      </div>

      <div className="grid gap-5 lg:grid-cols-12 lg:items-start">
        <div className="lg:col-span-7"><Panel q={summary} rows={8}>{(s) => <AccuracyPanel s={s} forTraining={gaps.data?.for_training} />}</Panel></div>
        <div className="lg:col-span-5">
          <Card className="p-5 lg:p-6">
            {/* The count is the whole backlog, the same number Today shows;
                the list under it is the newest fifty. The pill used to count
                the list, so it stopped at fifty while Today kept going. */}
            <CardHead icon={HelpCircle} tone="text-ochre" title={t('offCouldNotName')} sub={t('offCouldNotNameSub')}
              aside={gaps.data && gaps.data.total > 0 ? <Pill tone="ochre" className="shrink-0">{gaps.data.total}</Pill> : undefined} />
            {gaps.error && !gaps.data ? <div className="mt-4"><OError error={gaps.error} onRetry={gaps.reload} /></div>
              : !gaps.data ? <div className="mt-4"><PanelBone rows={4} /></div>
              : gaps.data.total === 0 ? (
                <p className="mt-4 text-sm text-soil-dark/70">{t('offNothingUnnamed')}</p>
              ) : <Gaps {...gaps.data} />}
          </Card>
        </div>
      </div>

      {(kcc.data?.available || spray.data?.available) && (
        <>
          <h2 className="pt-2 text-[14px] font-semibold text-soil-dark/85">{t('offOutsideMeasures')}</h2>
          <div className="grid gap-5 lg:grid-cols-2 lg:items-stretch">
            {kcc.data?.available && <KccPanel k={kcc.data} />}
            {spray.data?.available && <PesticidePanel p={spray.data} />}
            {spray.data?.sprayed && <SprayedPanel p={spray.data} />}
          </div>
        </>
      )}
    </>
  )
}

/** Newest first, five at a time. The officer's own words are the content, so
 *  they are set at reading size, and what the model guessed is underneath
 *  them rather than competing with them in a pill. */
function Gaps({ rows, total, elsewhere }: GapsData) {
  const { t, date } = useOT()
  const [all, setAll] = useState(false)
  const shown = all ? rows : rows.slice(0, 5)
  const here = total - elsewhere.reduce((n, e) => n + e.cases, 0)
  return (
    <>
      <ul className="mt-3 divide-y divide-soil-dark/[0.07]">
        {shown.map((g) => (
          <li key={g.id} className="py-3 flex gap-3">
            <span className="w-11 shrink-0 pt-0.5 text-[12px] tabular-nums text-soil-dark/70">{date(g.on)}</span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-sm font-medium">{g.district}</span>
                <span className="text-[12px] text-soil-dark/70">{t(`crop_${g.crop}`)}</span>
                {g.referred_to_lab && <Pill tone="sky" className="!py-0.5">{t('offSentToLab')}</Pill>}
              </div>
              {g.note && <p className="mt-1 text-sm leading-snug text-soil-dark/80 text-pretty">“{g.note}”</p>}
              <p className="mt-1 text-[12px] text-soil-dark/70">
                {g.model_label && <>{t('offModelSaid', { name: labelName(g.model_label, t) })} · </>}
                {g.expert}
                {' · '}<Link to={`/officer/queue?case=${g.case_id}&status=all`} className="text-leaf-deep hover:underline underline-offset-2">{t('offCaseN', { id: g.case_id })}</Link>
              </p>
            </div>
          </li>
        ))}
      </ul>
      {here > rows.length && <p className="mt-2 text-[12px] text-soil-dark/70">{t('offNewestOf', { n: rows.length, total: here })}</p>}
      {rows.length > 5 && (
        <button type="button" onClick={() => setAll((v) => !v)}
          className="mt-2 text-[13px] font-medium text-leaf-deep hover:underline underline-offset-2">
          {all ? t('offShowFewer') : t('offShowAll', { n: rows.length })}
        </button>
      )}
      {/* Fields this officer cannot open: how many, where and on what, and
          none of what was written about them. */}
      {elsewhere.length > 0 && (
        <div className={rows.length ? 'mt-3 border-t border-soil-dark/[0.07] pt-3' : 'mt-4'}>
          <p className="text-[12px] text-soil-dark/70">{t('offGapsElsewhere')}</p>
          <ul className="mt-1.5 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {elsewhere.map((e) => (
              <li key={`${e.district}-${e.crop}`} className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 truncate">{e.district} <span className="text-[12px] text-soil-dark/70">{t(`crop_${e.crop}`)}</span></span>
                <span className="tabular-nums font-medium">{e.cases}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  )
}
