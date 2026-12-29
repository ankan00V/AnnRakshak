// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import { aroundWord } from './wholeWord'

const FILES = import.meta.glob<Record<string, string>>('../locales/*.json', { eager: true, import: 'default' })
const TABLES = Object.fromEntries(Object.entries(FILES).map(([f, table]) => [f.slice(11, -5), table]))
// Odia is switched off in the app until its table is ready.
const LANGS = Object.keys(TABLES).filter((l) => l !== 'od')

describe('the emphasised word of a translated title', () => {
  it('takes the ending with it', () => {
    expect(aroundWord('প্রত্যেক কৃষকের জন্য', 'কৃষক')).toEqual(['প্রত্যেক ', 'কৃষকের', ' জন্য'])
    expect(aroundWord('ప్రతి రైతుకు పంట', 'రైతు')).toEqual(['ప్రతి ', 'రైతుకు', ' పంట'])
    expect(aroundWord('हर किसान के लिए', 'हर किसान')).toEqual(['', 'हर किसान', ' के लिए'])
    expect(aroundWord('nothing here', 'farmer')).toBeNull()
  })

  it.each(LANGS)('is in the front page title in %s, and no part starts with a loose vowel sign', (lang) => {
    const table = TABLES[lang]
    const parts = aroundWord(table.landHeroTitle, table.landHeroEmph)
    expect(parts).not.toBeNull()
    expect(parts!.join('')).toBe(table.landHeroTitle)
    for (const p of parts!) expect(p).not.toMatch(/^\p{M}/u)
  })
})

describe('a vowel sign with no letter to sit on, which shows as a dotted circle', () => {
  it.each(LANGS)('is in no line in %s', (lang) => {
    // At the start, after a space or a mark, or glued to a name put in later.
    const loose = Object.entries(TABLES[lang]).filter(([, v]) => /(^|[^\p{L}\p{M}\u200c\u200d])\p{M}/u.test(v))
    expect(loose).toEqual([])
  })
})

describe("the helper's name", () => {
  // Krishi is farming (कृषि). Translators wrote it as the god Krishna.
  const NAME: Record<string, string> = {
    hi: 'कृषि', mr: 'कृषी', bn: 'কৃষি', gu: 'કૃષિ', kn: 'ಕೃಷಿ', ml: 'കൃഷി', pa: 'ਕ੍ਰਿਸ਼ੀ', ta: 'கிரிஷி', te: 'కృషి',
  }
  it.each(Object.keys(NAME))('is Krishi, in its own letters, wherever it is named in %s', (lang) => {
    const table = TABLES[lang]
    expect(table.krishiName).toBe(NAME[lang])
    for (const key of ['krishiAsk', 'krishiThinking', 'tour_krishi_t']) expect(table[key]).toContain(NAME[lang])
  })
})
