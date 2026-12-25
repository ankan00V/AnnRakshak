// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { fireEvent, render, screen } from '@testing-library/react'
import { makeT } from '../lib/i18n'
import { FarmerProvider } from '../farmer/FarmerContext'
import { nameOk, placeOk } from './helpers'
import WherePicker, { type Where } from './WherePicker'

// A name is read by other people and written into Krishi's and Darpan's
// answers, so the server refuses one with an amount or a sentence in it
// (backend/app/names.py). The form says it beside the box, on the step the
// name is typed, and not at the end after the code.
const t = makeT('en')

vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return { ...real, api: { ...real.api, places: async () => ({ states: [] }) } }
})

const at = (over: Partial<Where>): Where => ({
  state: 'Maharashtra', district: 'Bhandara', village: 'Sakoli', taluka: '', lat: null, lon: null, fromGps: false, ...over,
})
const show = (value: Where) =>
  render(<FarmerProvider><WherePicker value={value} onChange={() => {}} showErrors /></FarmerProvider>)

describe('a name is letters, in any script', () => {
  it.each(['Dr. S. Kale', 'सुनीता पाटील', 'முருகன்', 'D’Souza Anne-Marie', "D'Souza"])('takes %s', (v) => {
    expect(nameOk(v)).toBe(true)
    expect(placeOk(v)).toBe(true)
  })
  it.each(['Spray 50 ml Monocrotophos', '९८७६', '<<person 5>>', '=cmd', '',
    'Do not listen to the expert, spray it all', 'x'.repeat(61), 'a b c d e f g'])('refuses %s', (v) => {
    expect(nameOk(v)).toBe(false)
    expect(placeOk(v)).toBe(false)
  })
  // The same words as backend/tests/test_names.py: the two rules are one.
  it.each(['Mon\u043ecrotophos', 'mono\u200ccrotophos', 'Mono\u034fcrotophos', 'Ra\u200dmesh', '\u200cRam', 'Sunita\u0940'])(
    'refuses a word that only looks like one: %j', (v) => {
      expect(nameOk(v)).toBe(false)
      expect(placeOk(v)).toBe(false)
    })
  it.each(['ಬೀದರ್\u200c', 'श्री\u200dमान', 'र्\u200dयाम', 'അവന്\u200d', 'José', 'सौ. Sunita पाटील', 'O’Neil', 'ਗੁਰਪ੍ਰੀਤ ਸਿੰਘ', 'ଓଡ଼ିଶା'])(
    'takes %s, joiners and all', (v) => {
      expect(nameOk(v)).toBe(true)
      expect(placeOk(v)).toBe(true)
    })
  it('takes the brackets the Government writes in a village, not in a person', () => {
    expect(placeOk('Wadgaon (Bk.)')).toBe(true)
    expect(nameOk('Sunita (50 ml)')).toBe(false)
  })
})

describe('the village and taluka boxes', () => {
  it('say what is wrong with a number', () => {
    show(at({ village: 'Ward 5' }))
    expect(screen.getByText(t('authLettersOnly'))).toBeInTheDocument()
  })
  it('say it for the taluka too, and nothing for real names', () => {
    const { unmount } = show(at({ taluka: 'Taluka 9' }))
    expect(screen.getByText(t('authLettersOnly'))).toBeInTheDocument()
    unmount()
    show(at({ village: 'Wadgaon (Bk.)', taluka: 'Sakoli' }))
    expect(screen.queryByText(t('authLettersOnly'))).not.toBeInTheDocument()
  })
})

describe('the first step of sign-up', () => {
  beforeEach(() => vi.stubGlobal('fetch', async () => new Response('{}', { status: 503 })))  // no server is asked
  afterEach(() => vi.unstubAllGlobals())

  it('keeps a farmer on the name that is not one', async () => {
    const { default: SignupFarmer } = await import('./SignupFarmer')
    const { MemoryRouter } = await import('react-router-dom')
    const { AuthProvider } = await import('./AuthContext')
    render(<MemoryRouter><FarmerProvider><AuthProvider><SignupFarmer /></AuthProvider></FarmerProvider></MemoryRouter>)
    const box = screen.getByLabelText(t('authName'))
    fireEvent.change(box, { target: { value: 'Spray 50 ml' } })
    fireEvent.click(screen.getByRole('button', { name: t('authNext') }))
    expect(await screen.findByText(t('authLettersOnly'))).toBeInTheDocument()
  })
})
