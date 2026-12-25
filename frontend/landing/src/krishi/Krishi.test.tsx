// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { KrishiAnswer, Me } from '../api/types'
import { AuthProvider } from '../auth/AuthContext'
import { FarmerProvider } from '../farmer/FarmerContext'
import { makeT } from '../lib/i18n'
import { askKrishi } from './bus'
import Krishi from './Krishi'

// Krishi answers in the language the farmer wrote in, Odia included. The
// voice has no Odia, so an Odia answer offers no Listen button that can only
// fail, and is tagged with the standard code a screen reader knows.
const t = makeT('en')
const krishiAsk = vi.fn()

vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => ({ id: 1, role: 'farmer', name: 'Asha', lang: 'en', is_demo: false } as Me),
      farms: async () => [],
      krishiHello: async () => ({ text: 'Namaste', suggestions: [] }),
      krishiAsk: (...a: unknown[]) => krishiAsk(...a),
    },
  }
})

const answer = (over: Partial<KrishiAnswer>): KrishiAnswer => ({
  topic: null, text: '', steps: [], go: [], suggestions: [], ...over,
}) as KrishiAnswer

async function ask(text: string) {
  render(
    <MemoryRouter initialEntries={['/app']}>
      <AuthProvider><FarmerProvider><Krishi /></FarmerProvider></AuthProvider>
    </MemoryRouter>,
  )
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  await act(async () => { askKrishi(text) })
}

describe('Krishi in a language the voice cannot speak', () => {
  it('offers no Listen button on an Odia answer, and tags it as Odia', async () => {
    krishiAsk.mockResolvedValue(answer({ text: 'ଧାନରେ ପୋକ', lang: 'od' as KrishiAnswer['lang'] }))
    await ask('ଧାନରେ ପୋକ ଲାଗିଛି')
    const reply = await screen.findByText('ଧାନରେ ପୋକ')
    expect(reply.closest('[lang]')).toHaveAttribute('lang', 'or-IN')
    expect(screen.queryByRole('button', { name: t('listen') })).not.toBeInTheDocument()
  })

  it('still offers it on a Marathi answer', async () => {
    krishiAsk.mockResolvedValue(answer({ text: 'भातावर कीड', lang: 'mr' }))
    await ask('भातावर कीड आहे')
    await screen.findByText('भातावर कीड')
    expect(await screen.findByRole('button', { name: /listen|ऐका/i })).toBeInTheDocument()
  })
})
