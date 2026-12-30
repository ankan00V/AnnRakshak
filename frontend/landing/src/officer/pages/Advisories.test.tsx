// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { AdvisoryPreview, Me } from '../../api/types'
import { AuthProvider } from '../../auth/AuthContext'
import { clearCache } from '../../lib/hooks'
import Advisories from './Advisories'

// The shared demo officer is every visitor at once, and what it sent used to
// land on the demo fields the next visitor reads. It is shown what would go
// out, in full, and offered registration where the send button would be.
let me: Me
const issueAdvisory = vi.fn()

const PREVIEW: AdvisoryPreview = {
  target: 'rice_brown_spot', name: 'Brown spot', crop: 'rice', kind: 'advisory', districts: ['Bhandara'],
  farms: 3, over_limit: false,
  // The preview opens in the officer's own language, here English.
  reason: { en: 'Brown spot is building in Bhandara.' },
  tasks: { en: ['Look at the lower leaves.'] }, by_district: { Bhandara: 3 },
}

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => me,
      outlook: async () => [],
      advisoryHistory: async () => [],
      authOptions: async () => ({ districts: ['Bhandara'] }),
      advisoryTargets: async () => [{ target: 'rice_brown_spot', name: 'Brown spot', alerted: 3 }],
      advisoryPreview: async () => PREVIEW,
      issueAdvisory: (...a: unknown[]) => issueAdvisory(...a),
    },
  }
})

const officer = (over: Partial<Me>): Me => ({
  id: 7, role: 'expert', name: 'Dr. Kale', phone: null, email: 'kale@example.com', lang: 'en', is_demo: false,
  created_at: null, profile: { districts: ['Bhandara'] }, ...over,
}) as Me

async function previewOne() {
  render(<MemoryRouter><AuthProvider><Advisories /></AuthProvider></MemoryRouter>)
  const problem = await screen.findByRole('combobox', { name: /problem/i })
  await screen.findByRole('option', { name: /brown spot/i })
  await userEvent.selectOptions(problem, 'rice_brown_spot')
  await userEvent.click(screen.getByRole('button', { name: /see what would be sent/i }))
  await screen.findByText(/brown spot is building in bhandara/i)
}

beforeEach(() => {
  issueAdvisory.mockReset()
  clearCache()
  sessionStorage.clear()
  localStorage.clear()
})

describe('issuing an advisory', () => {
  it('lets a registered officer send what they previewed', async () => {
    me = officer({})
    issueAdvisory.mockResolvedValue({ id: 1, sent: 3, skipped: 0, districts: ['Bhandara'], target: 'rice_brown_spot', kind: 'advisory' })
    await previewOne()
    await userEvent.click(screen.getByRole('button', { name: /send to 3 farms/i }))
    expect(issueAdvisory).toHaveBeenCalledTimes(1)
    expect(await screen.findByText(/sent to 3 farms/i)).toBeInTheDocument()
  })

  it('shows the demo officer what would go out and offers registration in place of the send', async () => {
    me = officer({ id: 99, name: 'Demo expert', is_demo: true })
    sessionStorage.setItem('ar.demo-tab', '1')   // the tab the demo was opened in
    await previewOne()
    expect(screen.getByText(/look at the lower leaves/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /send to/i })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /register as an officer/i })).toHaveAttribute('href', '/signup/expert')
    expect(issueAdvisory).not.toHaveBeenCalled()
  })
})
