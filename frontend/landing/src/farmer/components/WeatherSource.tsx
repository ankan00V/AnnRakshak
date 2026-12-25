// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { WeatherView } from '../../api/types'
import { useFarmer } from '../FarmerContext'
import { ago } from '../weatherSource'

/** The age line a weather panel wears. A fresh copy shows the time it was
 *  fetched; one older than the server's limit says how old it is, because
 *  "Updated 14:05" over a forecast from three days ago reads as this
 *  afternoon's. */
export function WeatherAge({ v, tone = 'photo' }: { v: WeatherView; tone?: 'photo' | 'panel' }) {
  const { t, lang } = useFarmer()
  if (!v.outdated) {
    return tone === 'photo'
      ? <p className="mt-0.5 pl-[22px] text-[13px] opacity-90">{t('updatedAt').replace('{t}', v.fetched_at.slice(11, 16))}</p>
      : null
  }
  const text = t('wxSavedAgo').replace('{when}', ago(v.age_minutes ?? 0, lang))
  return tone === 'photo'
    ? <p role="status" className="ml-[22px] mt-1 inline-block rounded-full bg-[#fbf0dc] px-2.5 py-0.5 text-[13px] font-semibold text-[#7a4f12]">{text}</p>
    : <p role="status" className="mt-3 rounded-xl bg-[#fbf0dc] px-3 py-1.5 text-[13px] font-semibold text-[#7a4f12]">{text}</p>
}
