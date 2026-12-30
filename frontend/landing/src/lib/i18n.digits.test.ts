// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { dateLocale } from './i18n'

// A Marathi forecast card read '२५ बुध' beside '28°': two digit systems on
// one card, which a farmer comparing days at a glance has to switch between.
// Dates follow every other number in the app, in Latin digits.
describe('one digit system on a card', () => {
  it.each(['mr', 'bn', 'hi', 'ta'] as const)('writes %s dates in Latin digits', (lang) => {
    const day = new Date(2026, 10, 25).toLocaleDateString(dateLocale(lang), { weekday: 'short', day: 'numeric' })
    expect(day).toMatch(/25/)
    expect(day).not.toMatch(/[०-९০-৯]/)  // Devanagari and Bengali digits
  })

  it('keeps the language\'s own words for the month', () => {
    const month = new Date(2026, 10, 25).toLocaleDateString(dateLocale('mr'), { month: 'long' })
    expect(month).toMatch(/[ऀ-ॿ]/)
  })
})
