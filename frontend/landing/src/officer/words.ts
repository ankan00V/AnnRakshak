// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Sentences the officer console builds, kept apart from the components
 *  that show them. */
import type { OT } from './lang'

/** The officer translator's two halves: `t` for a sentence, `tn` for one that
 *  turns on a count (`${base}One` for 1, `${base}` otherwise, with {n}). */
export interface Say {
  t: OT
  tn: (base: string, n: number, vars?: Record<string, string | number>) => string
}

/** What one press of "re-read" did, in a sentence. A case the model could
 *  not read (photo gone, or a crop with no photo model) is said apart from
 *  the ones it read, so a press that changed nothing does not claim it did. */
export function rereadSaid(
  r: { reread: number; skipped?: number; left?: number; actions: Record<string, number> },
  { t, tn }: Say,
): string {
  const sure = r.actions.now_confident ?? 0
  const notCrop = r.actions.retake_suggested ?? 0
  const parts = [r.reread === 0
    ? t(r.skipped ? 'offRereadNone' : 'offRereadAllCurrent')
    : `${tn('offRereadRead', r.reread)} ${notCrop
      ? t('offRereadSureNotCrop', { n: sure, m: notCrop })
      : t('offRereadSure', { n: sure })}`]
  if (r.skipped) parts.push(tn('offRereadSkipped', r.skipped))
  if (r.left) parts.push(tn('offRereadLeft', r.left))
  if (r.reread > 0) parts.push(t('offRereadNothingClosed'))
  return parts.join(' ')
}
