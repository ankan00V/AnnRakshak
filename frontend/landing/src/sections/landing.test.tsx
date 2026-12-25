// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '../auth/AuthContext'
import { FarmerProvider } from '../farmer/FarmerContext'
import { LANG_KEY, makeT } from '../lib/i18n'
import { MEASURED } from '../lib/measured'
import mr from '../locales/mr.json'
import { ISSUES_URL, REPO_URL } from '../lib/project'
import FinalCta from './FinalCta'
import HelpsYou from './HelpsYou'

// The landing page is read by people deciding whether to believe the rest:
// its links have to go somewhere, and its figures have to be ours.
const never = () => new Promise<never>(() => {})
beforeEach(() => { vi.stubGlobal('fetch', never); localStorage.clear() })
afterEach(() => vi.unstubAllGlobals())

const show = (section: React.ReactNode) => render(
  <MemoryRouter><AuthProvider><FarmerProvider>{section}</FarmerProvider></AuthProvider></MemoryRouter>)
const t = makeT('en')

describe('the landing page', () => {
  it('links to the project where it really is', () => {
    show(<FinalCta />)
    expect(screen.getByRole('link', { name: t('landCode') })).toHaveAttribute('href', REPO_URL)
    expect(screen.getByRole('link', { name: t('landAskTeam') })).toHaveAttribute('href', ISSUES_URL)
    const dead = [...document.querySelectorAll('a')].filter((a) => /annrakshak\.in|github\.com\/annrakshak/.test(a.href))
    expect(dead).toEqual([])
  })

  it('quotes the measured figures, and says what they were measured on', () => {
    show(<HelpsYou />)
    expect(screen.getByText(`${MEASURED.rightPct}%`)).toBeInTheDocument()
    expect(screen.getByText('46 / 47')).toBeInTheDocument()
    expect(screen.getByText('2,62,778')).toBeInTheDocument()
    expect(screen.getByText(/on 2,488 test photos/)).toBeInTheDocument()
    expect(screen.getByText(t('landMeasuredNote'))).toBeInTheDocument()
  })

  it('writes them in Latin digits in Marathi too', async () => {
    localStorage.setItem(LANG_KEY, JSON.stringify('mr'))
    show(<HelpsYou />)
    expect(await screen.findByText(mr.landMeasured)).toBeInTheDocument()   // the language has loaded
    expect(screen.getByText('2,62,778')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/[०-९]/)
  })
})
