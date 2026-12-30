// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useMemo } from 'react'
import type { CaseBundle, Lang, TargetView } from '../api/types'
import { useOT, type OT } from '../officer/lang'

/** Questions a farmer may have waiting at once (talk.MAX_WAITING). */
export const MAX_WAITING = 3

/** A field on the case page's forms. */
export const DFIELD = 'mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'
export const DAREA = 'mt-1.5 w-full rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'
/** The dark-green press, and the quiet one beside it. */
export const DGO = 'flex min-h-[44px] items-center justify-center gap-1.5 rounded-full bg-[#1d4a2c] px-5 text-[14px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50'
export const DQUIET = 'flex min-h-[44px] items-center justify-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-soil-dark/85 ring-1 ring-soil-dark/15 hover:bg-[#f8f6f0] disabled:opacity-50'

/** The verdict that used to ask the farmer for another photo. Asking is a
 *  question on the open case now; the label is still on cases answered before. */
export const NEW_PHOTO = 'new_photo'

/** A label's name as the officer reads it: the knowledge base's own, or the
 *  verdicts that sit outside it. */
export function labelName(id: string, labels: TargetView[], t: OT): string {
  if (id === 'healthy') return t('offHealthyOption')
  if (id === 'other') return t('offOtherOption')
  if (id === NEW_PHOTO) return t('offNewPhotoAsked')
  return labels.find((c) => c.id === id)?.name ?? id.replace(/_/g, ' ')
}

/** The language a note is written in, when the console's language says so.
 *  Only Hindi and Marathi need saying: they share a script, and every other
 *  script names its own language to the translator. */
export const noteLang = (lang: Lang): Lang | null => (lang === 'hi' || lang === 'mr' ? lang : null)

const VERDICT_WORDS = { title: 'offFinalDiagnosis', choose: 'offChooseDiagnosis', healthy: 'offHealthyOption' }

/** Every diagnosis an officer may give, the photo-diagnosable first, then the
 *  ones that sit outside the model's list. `words` are the keys it speaks
 *  with: a laboratory's finding, or a colleague's view, is asked for the same
 *  way in its own terms. */
export function LabelSelect({ b, value, onChange, top, words = VERDICT_WORDS }: {
  b: CaseBundle; value: string; onChange: (v: string) => void; top?: string; words?: typeof VERDICT_WORDS
}) {
  const { t } = useOT()
  const groups = useMemo(() => {
    const photo = b.candidate_labels.filter((c) => c.tier === 'diagnosable')
    const insp = b.candidate_labels.filter((c) => c.tier !== 'diagnosable')
    return [['offPhotoDiagnosable', photo], ['offNeedsInspection', insp]] as const
  }, [b.candidate_labels])
  return (
    <label className="block text-[13px] font-semibold text-soil-dark/80">
      {t(words.title)}
      <select value={value} onChange={(e) => onChange(e.target.value)} className={DFIELD}>
        {!value && <option value="" disabled>{t(words.choose)}</option>}
        {groups.map(([g, items]) => items.length > 0 && (
          <optgroup key={g} label={t(g)}>
            {items.map((c) => <option key={c.id} value={c.id}>{c.name}{c.id === top ? t('offModelTopGuess') : ''}</option>)}
          </optgroup>
        ))}
        {/* The model only knows what it was trained on. A crop can be fine,
            and a real problem can sit outside the knowledge base entirely. */}
        <optgroup label={t('offNeither')}>
          <option value="healthy">{t(words.healthy)}</option>
          <option value="other">{t('offOtherOption')}</option>
        </optgroup>
      </select>
    </label>
  )
}
