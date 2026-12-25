// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { CaseBrief, Lang } from '../../api/types'
import { dateLocale } from '../../lib/i18n'
import { useFarmer } from '../FarmerContext'

/** When the expert has to have answered: the desk's own deadline, which runs
 *  in office hours (backend services.office_deadline).
 *
 *  It said "about 20 minutes", worked out as queue position times twenty, at
 *  any hour of the night, while the desk actually had eight office hours. A
 *  farmer told to hold off spraying until the expert replies should be told
 *  when that is. A case no expert has taken yet says that instead. */
export function answerWhen(respondBy: string | null, lang: Lang, today: string, tomorrow: string) {
  if (!respondBy) return null
  const due = new Date(respondBy)
  if (Number.isNaN(due.getTime())) return null
  const time = due.toLocaleTimeString(dateLocale(lang), { hour: 'numeric', minute: '2-digit' })
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((midnight(due) - midnight(new Date())) / 864e5)
  const day = days <= 0 ? today : days === 1 ? tomorrow
    : due.toLocaleDateString(dateLocale(lang), { weekday: 'short', day: 'numeric' })
  return { time, day }
}

/** The tile: the time big, the day under it. */
export function AnswerByTile({ kase, as = 'div' }: { kase: CaseBrief; as?: 'div' | 'dl' }) {
  const { t, lang } = useFarmer()
  const when = answerWhen(kase.respond_by, lang, t('dayToday'), t('dayTomorrow'))
  const Label = as === 'dl' ? 'dt' : 'p'
  const Value = as === 'dl' ? 'dd' : 'p'
  return (
    <div className="rounded-[20px] bg-[#f5f7f1] p-4">
      <Label className="text-[13px] text-soil-dark/75">{t('answerBy')}</Label>
      {when ? (
        <Value className="mt-1 text-[26px] font-semibold tabular-nums leading-tight">
          {when.time} <span className="block text-[15px] font-normal">{when.day}</span>
        </Value>
      ) : (
        <Value className="mt-1 text-[15px] font-semibold leading-snug">{t('noExpertYet')}</Value>
      )}
    </div>
  )
}

/** The same, as one short chip. */
export function AnswerByChip({ kase }: { kase: CaseBrief }) {
  const { t, lang } = useFarmer()
  const when = answerWhen(kase.respond_by, lang, t('dayToday'), t('dayTomorrow'))
  return (
    <span className="rounded-full bg-sky-100 px-2.5 py-0.5 text-[13px] font-medium text-sky-800">
      {when ? `${t('answerBy')} ${when.day} ${when.time}` : t('noExpertYet')}
    </span>
  )
}
