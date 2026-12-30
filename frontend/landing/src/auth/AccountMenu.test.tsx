// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../api/client'
import type { Me } from '../api/types'
import { makeT } from '../lib/i18n'
import AccountMenu, { ERASE_TOKEN, confirmsErase, type PrivacyLabels } from './AccountMenu'

const erase = vi.fn()
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return { ...real, api: { ...real.api, eraseAccount: (c: string) => erase(c) } }
})

const FARMER: Me = {
  id: 1, role: 'farmer', name: 'Sunita Bhoyar', phone: '+919876543210',
  email: 'sunita@example.in', lang: 'ta', is_demo: false, farm_ids: [7],
  profile: { district: 'Bhandara', village: 'Mohadi' },
}
vi.mock('./AuthContext', () => ({ useAuth: () => ({ me: FARMER, logout: vi.fn() }) }))

const TABLES = import.meta.glob('../locales/*.json', { eager: true, import: 'default' }) as
  Record<string, Record<string, string>>

const english = makeT('en')
/** What a language's own screen says: its table, else English (as t() does). */
const say = (code: string, key: string) => TABLES[`../locales/${code}.json`]?.[key] ?? english(key)
/** Every language with a table, Odia included though the menu hides it. */
const CODES = ['en', ...Object.keys(TABLES).map((p) => p.replace(/^.*\/(\w+)\.json$/, '$1'))]

function labels(code: string): PrivacyLabels {
  const t = (k: string) => say(code, k)
  return {
    yourData: t('yourData'), downloadData: t('downloadData'), deleteAccount: t('deleteAccount'),
    deleteWhat: t('deleteWhat'), typeToConfirm: t('deleteTypeToConfirm'), confirmWord: t('deleteConfirmWord'),
    forever: t('deleteForever'), cancel: t('deleteCancel'), done: t('deleteDone'),
    offline: t('offline'), failed: t('notSaved'),
    what: t('privacyWhat'), phone: t('privacyPhone'), cookie: t('privacyCookie'),
    noAds: t('privacyNoAds'), server: t('privacyServer'), others: t('privacyOthers'),
  }
}

beforeEach(() => erase.mockReset())

describe('erasing an account can be done in every language', () => {
  // The fault: seven languages told the farmer to type DELETE while the button
  // only woke for the translated word, which the server then refused. Whatever
  // a language's prompt names, typing exactly that must arm the button.
  for (const code of CODES) {
    it(`${code}: the word the prompt names is the word that works`, () => {
      const prompt = say(code, 'deleteTypeToConfirm')
      const word = say(code, 'deleteConfirmWord')
      const named = prompt.includes(ERASE_TOKEN) ? ERASE_TOKEN : prompt.includes(word) ? word : null
      expect(named, `${code} prompt "${prompt}" names neither ${ERASE_TOKEN} nor "${word}"`).not.toBeNull()
      expect(confirmsErase(named!, word)).toBe(true)
      expect(confirmsErase(ERASE_TOKEN.toLowerCase(), word)).toBe(true)
      expect(confirmsErase('', word)).toBe(false)
    })
  }

  it('sends the fixed token, not the translated word, and says so when it fails', async () => {
    erase.mockRejectedValueOnce(new ApiError(0, 'offline'))
    const ta = labels('ta')
    render(<MemoryRouter><AccountMenu privacy={ta} /></MemoryRouter>)
    await userEvent.click(screen.getByRole('button', { name: FARMER.name }))
    await userEvent.click(screen.getByRole('button', { name: ta.deleteAccount }))
    await userEvent.type(screen.getByLabelText(ta.typeToConfirm), ta.confirmWord)
    await userEvent.click(screen.getByRole('button', { name: ta.forever }))
    expect(erase).toHaveBeenCalledWith(ERASE_TOKEN)
    // Before, a refusal left the screen exactly as it was.
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(ta.offline))
  })
})
