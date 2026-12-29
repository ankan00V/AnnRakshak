// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { WeatherView } from '../../api/types'
import { useFarmer } from '../FarmerContext'
import { ago } from '../weatherSource'

/** Says how old the weather is, only when it is old: a forecast from three
 *  days ago must not read as this afternoon's. A fresh copy says nothing; when
 *  it was fetched and which service sent it is no use to a farmer. (The
 *  services are named on the privacy page.) */
export function WeatherAge({ v, tone = 'photo' }: { v: WeatherView; tone?: 'photo' | 'panel' }) {
  const { t, lang } = useFarmer()
  if (!v.outdated) return null
  const text = t('wxSavedAgo').replace('{when}', ago(v.age_minutes ?? 0, lang))
  return tone === 'photo'
    ? <p role="status" className="ml-[22px] mt-1 inline-block rounded-full bg-[#fbf0dc] px-2.5 py-0.5 text-[13px] font-semibold text-[#7a4f12]">{text}</p>
    : <p role="status" className="mt-3 rounded-xl bg-[#fbf0dc] px-3 py-1.5 text-[13px] font-semibold text-[#7a4f12]">{text}</p>
}
