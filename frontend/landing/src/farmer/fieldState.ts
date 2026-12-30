// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { serverTime } from '../lib/dates'
import type { AlertView, ProblemView } from '../api/types'

/** What the badge on Home's field photo says. Low-literacy farmers read the
 *  badge, not the list under it, so the badge must never be kinder than the
 *  list: a disease advised yesterday is "under treatment", not "healthy".
 *
 *  - attention: something is waiting on the farmer or on an officer — a case
 *    with the district, a question the photo check is still asking, or a
 *    medium or high risk warning not yet answered.
 *  - treating: a problem is open and the farmer has been told what to do.
 *  - healthy: the latest photo check, within the last two weeks, found the
 *    crop healthy (or an expert said so), and nothing above applies.
 *  - quiet: none of that. "No warnings" — the app has not seen the crop, so
 *    it does not claim the crop is healthy. */
export type FieldState = 'attention' | 'treating' | 'healthy' | 'quiet'

/** How long a healthy photo check is good for. A crop can catch something in
 *  a fortnight; after that the app has no business vouching for it. */
export const HEALTHY_FOR_DAYS = 14

const isHealthyLabel = (label: string | null | undefined) => Boolean(label && /(^|_)healthy$/.test(label))

/** A photo check that came to nothing (too blurry, not a leaf) says nothing
 *  about the crop either way. */
const counts = (p: ProblemView) => p.gate_outcome !== 'retake'

export function fieldState(problems: ProblemView[], openAlerts: AlertView[], now: Date = new Date()): FieldState {
  const checks = problems.filter(counts)
  const open = checks.filter((p) => p.status === 'open')
  // Open with no advice yet: with an officer, or a question still unanswered.
  const waiting = open.some((p) => p.case?.status === 'open' || (!p.advisory_source && !p.expert))
  const warned = openAlerts.some((a) => a.level === 'high' || a.level === 'medium')
  if (waiting || warned) return 'attention'
  if (open.length > 0) return 'treating'
  // The newest check decides: a healthy photo from last month does not cover
  // a disease found last week.
  const latest = [...checks].sort((a, b) => (b.opened_at ?? '').localeCompare(a.opened_at ?? ''))[0]
  if (latest?.opened_at && (isHealthyLabel(latest.target) || isHealthyLabel(latest.expert?.final_label))) {
    const age = (now.getTime() - serverTime(latest.opened_at).getTime()) / 86_400_000
    if (age <= HEALTHY_FOR_DAYS) return 'healthy'
  }
  return 'quiet'
}
