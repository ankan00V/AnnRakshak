// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { LANG_KEY, phoneLang } from './i18n'
import { localePreloadScript } from './localePreload'

// What the build writes into index.html, run as the browser would run it.
const FILES = { mr: '/assets/mr-abc123.js', hi: '/assets/hi-def456.js' }
const run = () => new Function(localePreloadScript(FILES, LANG_KEY))()
const preloads = () => [...document.head.querySelectorAll('link[rel=modulepreload]')].map((l) => l.getAttribute('href'))

beforeEach(() => {
  document.head.querySelectorAll('link[rel=modulepreload]').forEach((l) => l.remove())
  localStorage.clear()
})

describe('the language table starts downloading with the app', () => {
  it('preloads the table of the language this phone chose', () => {
    localStorage.setItem(LANG_KEY, JSON.stringify('mr'))
    run()
    expect(preloads()).toEqual(['/assets/mr-abc123.js'])
  })

  it('asks for nothing in English, or for a language the build has no table for', () => {
    run()
    localStorage.setItem(LANG_KEY, JSON.stringify('en'))
    run()
    localStorage.setItem(LANG_KEY, JSON.stringify('toString'))
    run()
    expect(preloads()).toEqual([])
  })

  it('never stops the page over a broken stored value', () => {
    localStorage.setItem(LANG_KEY, '{not json')
    expect(run).not.toThrow()
    expect(preloads()).toEqual([])
  })

  it('starts with the language the phone is set to until one is chosen', () => {
    const asked = vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['fr-FR', 'mr-IN', 'en'])
    run()
    expect(preloads()).toEqual(['/assets/mr-abc123.js'])
    expect(phoneLang(['fr-FR', 'mr-IN', 'en'])).toBe('mr')
    expect(phoneLang(['en-IN', 'hi-IN'])).toBe('en')
    expect(phoneLang(['fr'])).toBe('en')
    asked.mockRestore()
  })
})
