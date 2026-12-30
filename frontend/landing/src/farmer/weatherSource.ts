// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { Lang } from '../api/types'
import { dateLocale } from '../lib/i18n'

/** "3 hours ago", "2 days ago" in the farmer's language. */
export function ago(minutes: number, lang: Lang): string {
  const f = new Intl.RelativeTimeFormat(dateLocale(lang), { numeric: 'auto' })
  if (minutes < 60) return f.format(-minutes, 'minute')
  if (minutes < 48 * 60) return f.format(-Math.round(minutes / 60), 'hour')
  return f.format(-Math.round(minutes / 1440), 'day')
}
