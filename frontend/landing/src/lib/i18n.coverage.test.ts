// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import { LANGS, makeT } from './i18n'

const SOURCES = import.meta.glob('../**/*.{ts,tsx}', {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

const TABLES = import.meta.glob('../locales/*.json', {
  eager: true, import: 'default',
}) as Record<string, Record<string, string>>

/** The English table, read out of i18n.ts itself. Asserting against this rather
 *  than against the keys screens are seen to ask for is the stronger test: it
 *  holds however a key is reached, including the ones built at runtime from a
 *  map or a template, which no scan of the source can see. */
const I18N_SRC = import.meta.glob('./i18n.ts', {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

const english = (() => {
  const src = Object.values(I18N_SRC)[0] ?? ''
  const from = src.indexOf('const en = {')
  const to = from >= 0 ? src.indexOf('\n}\n', from) : -1
  const block = from >= 0 && to > from ? src.slice(from, to) : ''
  return new Set([...block.matchAll(/^ {2}'?([A-Za-z0-9_+]+)'?:/gm)].map((m) => m[1]))
})()

/** Keys asked for with a literal, used to catch a screen asking for a key that
 *  does not exist at all — a typo renders the key name to the farmer. */
const asked = new Set<string>()
for (const [path, src] of Object.entries(SOURCES)) {
  if (path.includes('/locales/') || /\.test\.tsx?$/.test(path)) continue
  for (const m of src.matchAll(/\bt\('([A-Za-z0-9_]+)'\)/g)) asked.add(m[1])
}

/** English is authored in i18n.ts; every other language is a file, and a key
 *  missing from one is invisible: the lookup falls back to English and the
 *  farmer who chose Tamil simply reads English. Nothing else catches that. */
const SHIPPING = LANGS.map((l) => l.code).filter((c) => c !== 'en')

/** The {name}s in a line, each once, in order: what the screen will fill in.
 *  Said twice is allowed (a language may need the crop in both halves); lost,
 *  or renamed by a translator ({crop} into {फसल}), is not. */
const holes = (line: string) => [...new Set(line.match(/\{[^{}]*\}/g) ?? [])].sort()
const en = makeT('en')

/** Every locale file, Odia's included: it is kept for the day it is offered. */
const FILES = Object.entries(TABLES).map(([path, table]) => [path.replace(/^.*\/|\.json$/g, ''), table] as const)

describe('every string the app offers exists in every language it offers', () => {
  it('read the English table and the screens', () => {
    expect(english.size).toBeGreaterThan(600)
    expect(asked.size).toBeGreaterThan(200)
  })

  it('asks for no string that was never written', () => {
    expect([...asked].filter((k) => !english.has(k)).sort()).toEqual([])
  })

  for (const code of SHIPPING) {
    it(`speaks ${code}`, () => {
      const table = TABLES[`../locales/${code}.json`]
      expect(table, `no locale file for ${code}`).toBeTruthy()
      const missing = [...english].filter((k) => !table[k]?.trim()).sort()
      expect(missing, `${code} falls back to English for these`).toEqual([])
    })
  }

  it('has lines with placeholders to compare', () => {
    expect([...english].filter((k) => holes(en(k)).length).length).toBeGreaterThan(100)
  })

  // A dropped {crop} is a sentence about no crop, and a renamed one is shown
  // to the farmer with its braces on. The backend refuses such a line in its
  // own memory (test_translation_memory_refuses_broken_placeholders).
  it.each(FILES)('fills the same blanks in %s as in English', (_code, table) => {
    const broken = Object.entries(table)
      .filter(([k, said]) => english.has(k) && holes(said).join() !== holes(en(k)).join())
      .map(([k, said]) => `${k}: ${holes(en(k)).join(' ') || 'none'} became ${holes(said).join(' ') || 'none'}`)
    expect(broken).toEqual([])
  })
})

it('keeps the three scan steps apart in every language', () => {
  // The screen splits this line on "|"; two languages had lost the marks and
  // showed one run-on step.
  for (const [path, table] of Object.entries(TABLES)) {
    expect((table.scanSteps ?? '').split('|').length, path).toBe(3)
  }
})
