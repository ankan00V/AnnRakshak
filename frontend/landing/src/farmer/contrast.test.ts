// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

// Farmers read these screens outdoors, on cheap phones, in sunlight. WCAG AA
// asks 4.5:1 for text this size; these pin the colours that fell short —
// above all the line saying a diagnosis came from a demo model, which is an
// honesty guarantee and has to be readable.
const SOURCES = import.meta.glob(['./**/*.tsx', './**/*.ts', '../krishi/**/*.tsx', '../auth/**/*.tsx'], {
  eager: true, query: '?raw', import: 'default',
}) as Record<string, string>
// Preview.tsx draws a miniature phone beside the sign-up form: a picture of
// the app at a third of its size, not text anyone is asked to read there.
const code = Object.entries(SOURCES).filter(([p]) => !/\.test\.tsx?$/.test(p) && !p.endsWith('/Preview.tsx'))

const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255)
const lin = (v: number) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
const lum = (c: number[]) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])
const over = (fg: number[], a: number, bg: number[]) => fg.map((f, i) => f * a + bg[i] * (1 - a))
const ratio = (a: number[], b: number[]) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p)
  return (x + 0.05) / (y + 0.05)
}
const SOIL = hex('#2b1d12')
const WHITE = hex('#ffffff')
const MINT = hex('#f5f7f1')
const OCHRE = hex('#c8862d')

describe('text a farmer can read in sunlight', () => {
  it('the colours chosen pass AA', () => {
    expect(ratio(SOIL, OCHRE)).toBeGreaterThanOrEqual(4.5)                       // the stub-model banner
    expect(ratio(WHITE, hex('#2f6a39'))).toBeGreaterThanOrEqual(4.5)             // the active side-nav
    expect(ratio(over(SOIL, 0.75, WHITE), WHITE)).toBeGreaterThanOrEqual(4.5)    // secondary text
    expect(ratio(over(SOIL, 0.7, MINT), MINT)).toBeGreaterThanOrEqual(4.5)       // placeholders
    expect(ratio(hex('#f2c27a'), over(OCHRE, 0.2, SOIL))).toBeGreaterThanOrEqual(4.5)  // the harvested pill
  })

  it('the colours replaced did not', () => {
    expect(ratio(WHITE, OCHRE)).toBeLessThan(4.5)
    expect(ratio(WHITE, hex('#4b8b3b'))).toBeLessThan(4.5)
    expect(ratio(over(SOIL, 0.55, WHITE), WHITE)).toBeLessThan(4.5)
  })

  it('puts no white text on ochre, and the side-nav\'s active tab is on the darker green', () => {
    const bad = code.filter(([, s]) => /bg-ochre [^'"`]*text-white/.test(s)).map(([p]) => p)
    expect(bad).toEqual([])
    expect(SOURCES['./FarmerApp.tsx']).not.toMatch(/on \? 'bg-\[#4b8b3b\] text-white/)
  })

  it('writes no words in soil-dark fainter than 65%', () => {
    // Words, that is: an aria-hidden span around an icon is held to 3:1, not 4.5.
    const faint = /<(p|span|label|dt|dd|li|h[1-6]|small)\b(?![^>]*aria-hidden)[^>]*\btext-soil-dark\/(?:[1-5]\d|60)\b/
    const placeholder = /placeholder:text-soil-dark\/(?:[1-5]\d|60)\b/
    const bad = code.filter(([, s]) => faint.test(s) || placeholder.test(s)).map(([p]) => p)
    expect(bad).toEqual([])
  })
})
