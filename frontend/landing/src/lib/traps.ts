import type { TargetView } from '../api/types'
import type { TKey } from './i18n'

export type TrapRule = NonNullable<TargetView['trap']>

/** Nights in a row a catch must stay at the level before an alert. A nightly
 *  bollworm level needs three (risk.score_traps); a weekly total or the first
 *  moths need none beyond the reading itself. */
export function nightsNeeded(r: TrapRule): number {
  return r.per === 'night' ? r.nights ?? 1 : 1
}

/** What goes beside the pest's name in the trap form. The run of nights is in
 *  it: the form says a catch at the level shown alerts, and "ETL 8" alone made
 *  one bad night answered "Recorded" look like a broken promise. */
export function trapRuleLabel(r: TargetView['trap'], t: (k: TKey) => string): string {
  if (!r) return ''
  if (r.per === 'arrival') return ` · ${t('trapArrival')}`
  const level = ` · ETL ${r.etl} ${t(r.per === 'week' ? 'perTrapWeek' : 'perTrapNight')}`
  const n = nightsNeeded(r)
  return n > 1 ? `${level}, ${t('trapNightsRun').replace('{n}', String(n))}` : level
}

/** One night's catch at a nightly level that needs more nights than this one:
 *  worth saying, since it raises no alert yet. */
export function atLevelNotYet(r: TargetView['trap'], count: number, traps: number): boolean {
  return r?.per === 'night' && r.etl != null && nightsNeeded(r) > 1 && count / Math.max(1, traps) >= r.etl
}
