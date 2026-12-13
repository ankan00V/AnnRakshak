/** Sentences the officer console builds, kept apart from the components
 *  that show them. */

/** "1 farm", "2 farms". The console counts farms, cases and officers all over,
 *  and a district screen that says "1 farms" reads as unfinished to the person
 *  whose district it is. */
export const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`

/** What one press of "re-read" did, in a sentence. A case the model could
 *  not read (photo gone, or a crop with no photo model) is said apart from
 *  the ones it read, so a press that changed nothing does not claim it did. */
export function rereadSaid(r: { reread: number; skipped?: number; left?: number; actions: Record<string, number> }): string {
  const sure = r.actions.now_confident ?? 0
  const notCrop = r.actions.retake_suggested ?? 0
  const parts = [r.reread === 0
    ? (r.skipped ? 'No case could be read again.' : 'Every open case was read by the model now deployed.')
    : `${many(r.reread, 'case')} read again. ${sure} the model is now sure of — first in the queue, for one-press confirms`
      + (notCrop ? `; ${notCrop} not a crop photo` : '') + '.']
  if (r.skipped) parts.push(`${many(r.skipped, 'case')} left as decided: the photo is gone or the crop has no photo model.`)
  if (r.left) parts.push(`${many(r.left, 'more case')} to go — press again.`)
  if (r.reread > 0) parts.push('Nothing was closed and no farmer was told anything.')
  return parts.join(' ')
}
