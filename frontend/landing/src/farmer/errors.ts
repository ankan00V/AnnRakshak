// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { ApiError } from '../api/client'
import type { Lang } from '../api/types'

/** The server's names for refusals a farmer can meet, and the sentence for
 *  each in the farmer's own language. The server also sends an English
 *  sentence with each; that one is for officers' screens and scripts. */
const BY_CODE: Record<string, string> = {
  image_empty: 'errImageUnreadable',
  image_unreadable: 'errImageUnreadable',
  image_too_large: 'errImageTooLarge',
  email_invalid: 'errEmailInvalid',
  email_missing: 'errEmailMissing',
  email_not_sent: 'errEmailNotSent',
  demo_read_only: 'demoReadOnlyShort',
}

/** Text that is only Latin letters, digits and punctuation: on a Hindi or
 *  Marathi screen that is English the server wrote for a developer. */
const LATIN_ONLY = /^[\x20-\x7e–—‘’“”]*$/

/** What to tell a farmer about a request that failed, in their language.
 *
 *  Never the server's raw words: those are English, sometimes a pydantic list
 *  in JSON, and a dropped connection arrives as the bare word "offline". A
 *  sentence the server wrote in the farmer's own language (a few refusals are
 *  composed per language) is passed through; everything else becomes one
 *  plain sentence that says what the farmer can do about it. */
export function farmerMessage(e: unknown, t: (k: string) => string, lang: Lang): string {
  if (!(e instanceof ApiError)) {
    // A fetch the app made directly (a photo read back from the server) fails
    // with the browser's own English: to the farmer that is no signal.
    if (e instanceof TypeError || (e instanceof Error && e.message === 'offline')) return t('offline')
    // Errors the app made itself are already in the farmer's language.
    return e instanceof Error && e.message ? e.message : t('errGeneric')
  }
  if (e.status === 0) return t('offline')
  if (e.code && BY_CODE[e.code]) return t(BY_CODE[e.code])
  // A refusal that is only a code nobody here knows: its name is not a sentence.
  if (e.code && e.message === e.code) return t('errGeneric')
  if (e.status === 413) return t('errImageTooLarge')
  if (e.status === 429) return t('errBusy')
  if (e.status >= 500) return t('errServer')
  const text = e.message.trim()
  if (!text || text.startsWith('[') || text.startsWith('{')) return t('errGeneric')
  if (lang !== 'en' && LATIN_ONLY.test(text)) return t('errGeneric')
  return text
}
