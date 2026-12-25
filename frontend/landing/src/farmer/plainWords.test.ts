// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

// English that reached farmers in every language: a "LIVE" badge on the
// live-walk screens, "mm" and "km/h" after the numbers, the jargon "ETL" in
// the trap picker, and an English name for the code box a screen reader
// reads at the first step of sign-in. Each now comes from the farmer's own
// language table; this keeps new ones from creeping back.
const SOURCES = import.meta.glob(['./**/*.tsx', '../krishi/**/*.tsx', '../auth/**/*.tsx'], {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

const screens = Object.entries(SOURCES).filter(([p]) => !/\.test\.tsx$/.test(p))

const offenders = (pattern: RegExp) => screens.filter(([, src]) => pattern.test(src)).map(([p]) => p)

describe('no hard-coded English on the farmer\'s screens', () => {
  it('read the screens', () => expect(screens.length).toBeGreaterThan(30))
  it('has no LIVE badge in English', () => expect(offenders(/>\s*LIVE\s*</)).toEqual([]))
  it('writes no unit in English after a number', () => expect(offenders(/\}\s?(mm|km\/h)\b/)).toEqual([]))
  it('calls a trap threshold a warning level, not ETL', () => expect(offenders(/[`'"][^`'"]*\bETL\b/)).toEqual([]))
  it('gives no English name to a screen reader', () => expect(offenders(/aria-label="[A-Z][a-z]/)).toEqual([]))
})
