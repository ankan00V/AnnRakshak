// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { IndentLine } from '../api/types'
import type { OT } from './lang'

/** "15 cards" where the catalogue states a dose per hectare; otherwise the
 *  area, for the officer to read against the label. Never a made-up unit. */
export function quantity(s: IndentLine, t: OT): string {
  if (s.amount != null) {
    return s.pack === 'card' ? (s.amount === 1 ? t('offCardsNOne') : t('offCardsN', { n: s.amount }))
      : `${s.amount} ${s.pack ?? ''}`.trim()
  }
  return t('offForArea', { ha: s.hectares })
}

/** When to order, said the right way round. The screen said "Order by" a date
 *  45 days away, so an office read it as six weeks in hand; the institute's
 *  notice means cards ordered today arrive about then. */
export function orderLine(s: IndentLine, t: OT, date: (iso: string) => string): string | null {
  if (s.order === 'order_now' && s.arrives_by) return t('offOrderNowArrives', { date: date(s.arrives_by) })
  if (s.order === 'order_now_if_above' && s.arrives_by) {
    return t('offOrderNowIfAbove', { n: s.lead_time_above ?? '', date: date(s.arrives_by) })
  }
  return null
}
