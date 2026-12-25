// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { Lang, WeatherView } from '../api/types'
import { dateLocale } from '../lib/i18n'

/** "3 hours ago", "2 days ago" in the farmer's language. */
export function ago(minutes: number, lang: Lang): string {
  const f = new Intl.RelativeTimeFormat(dateLocale(lang), { numeric: 'auto' })
  if (minutes < 60) return f.format(-minutes, 'minute')
  if (minutes < 48 * 60) return f.format(-Math.round(minutes / 60), 'hour')
  return f.format(-Math.round(minutes / 1440), 'day')
}

/** Where the weather on screen came from, in a few words: the forecast
 *  model, whether "now" was measured at a station or modelled, and whether
 *  ISRO's satellite rain replaced the model's for the past days. Every number
 *  the app reasons from says where it came from; the weather screen is the
 *  one farmers look at most. */
export function sourceParts(v: WeatherView, t: (k: string) => string): string[] {
  const parts = [v.source.forecast]
  if (!v.outdated) {
    const observed = (v.source.current ?? '').includes('observed')
    parts.push(observed
      ? t('wxNowObserved').replace('{s}', v.current.station || 'OpenWeather')
      : t('how_modelled'))
  }
  if (v.source.rain) parts.push(t('wxIsroRain'))
  return parts
}
