// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { Role } from '../api/types'

export const PHONE_RE = /^(?:\+?91[\s-]?|0)?[6-9]\d{9}$/
export const EMAIL_RE = /^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$/
export const phoneOk = (v: string) => PHONE_RE.test(v.replace(/[\s-]/g, ''))
export const emailOk = (v: string) => EMAIL_RE.test(v.trim())

/** A person's or a village's name is letters, in any script, with the few marks
 *  names use: "Dr. S. Kale", "Wadgaon (Bk.)". The server holds the same rule
 *  (backend/app/names.py), and also refuses a pesticide or an amount in a name;
 *  here the letters are checked beside the box, before the farmer has gone on
 *  to the next step. */
const NAME_RE = /^\p{L}(?:[\p{L}\p{M} .'\u2019\u2010\u2011-]|\u200c|\u200d)*$/u
const PLACE_RE = /^\p{L}(?:[\p{L}\p{M} .'\u2019\u2010\u2011()&-]|\u200c|\u200d)*$/u
/** One word, one script: "Monocrotophos" with a Cyrillic "o" is not a name but
 *  reads as one. The zero-width joiners are part of spelling only in the
 *  scripts that use them ("ಬೀದರ್\u200c"), after a letter or its sign. */
const PLAIN = ['Latin', 'Ol_Chiki', 'Meetei_Mayek', 'Tibetan', 'Greek', 'Cyrillic']
const JOINING = ['Devanagari', 'Bengali', 'Gurmukhi', 'Gujarati', 'Oriya', 'Tamil', 'Telugu', 'Kannada', 'Malayalam',
  'Sinhala', 'Arabic']
const ONE_SCRIPT = [
  ...PLAIN.map((s) => new RegExp(`^\\p{Script=${s}}+$`, 'u')),
  ...JOINING.map((s) => new RegExp(`^(?:\\p{Script=${s}}[\\u200c\\u200d]*|(?<!^)\\p{Script=Inherited})+$`, 'u')),
]
const spelt = (v: string) => v.normalize('NFC').split(/[\s.\-'\u2019\u2010\u2011()&]+/).filter(Boolean)
  .every((word) => ONE_SCRIPT.some((re) => re.test(word)))
const short = (v: string) => [...v].length <= 60 && v.split(/\s+/).length <= 6
const named = (re: RegExp) => (v: string) => re.test(v.trim()) && short(v.trim()) && spelt(v.trim())
export const nameOk = named(NAME_RE)
export const placeOk = named(PLACE_RE)

/** Whether this server sends a farmer's sign-in code by SMS (`otp.sms` on
 *  /api/auth/options). When it does, a mobile number is all a farmer needs and
 *  the email is optional; when it does not, the code can only go by email.
 *  Read loosely, so an older server that never sent the flag means "no SMS". */
export const smsCodes = (options: unknown): boolean =>
  (options as { otp?: { sms?: boolean } } | null | undefined)?.otp?.sms === true

/** Whether a code that was just sent went by SMS. The server says which channel
 *  it really took: a farmer's SMS that failed falls back to their email. */
export const wentBySms = (sent: { channel: string } | null | undefined): boolean => sent?.channel === 'sms'

/** A farmer's mobile number as the screen shows it: +91 and the ten digits. */
export const showPhone = (v: string): string => `+91 ${v.replace(/\D/g, '').slice(-10)}`

/** Where each role lands after signing in. */
export const homeOf = (role: Role) => (role === 'expert' ? '/officer' : '/app')

/** A `next=` path from the query string, only if it stays on this site. */
export function safeNext(raw: string | null): string | null {
  return raw && raw.startsWith('/') && !raw.startsWith('//') ? raw : null
}
