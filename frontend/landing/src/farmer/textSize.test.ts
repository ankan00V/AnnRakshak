// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

// Devanagari, Tamil and Malayalam conjuncts at 11-12px are hard to read for
// older and low-literacy farmers, and some of the smallest text (dose and
// backing badges) carries safety meaning. 13px is the floor on the farmer's
// screens and in Krishi, in every language.
const SOURCES = import.meta.glob(['./**/*.tsx', '../krishi/**/*.tsx', '../ui/kit.tsx', '../auth/AccountMenu.tsx',
  '../auth/SignupFarmer.tsx', '../auth/parts.tsx'], {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>

describe('no text below 13px on a farmer screen', () => {
  it('uses no 9-12px size and no text-xs', () => {
    const small = Object.entries(SOURCES)
      .filter(([p, src]) => !/\.test\.tsx$/.test(p) && /\btext-\[(?:9|10|11|12)(?:\.\d+)?px\]|(?<![\w-])text-xs\b/.test(src))
      .map(([p]) => p)
    expect(Object.keys(SOURCES).length).toBeGreaterThan(20)
    expect(small).toEqual([])
  })
})
