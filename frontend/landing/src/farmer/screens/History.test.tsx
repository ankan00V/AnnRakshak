import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { ProblemView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import { ProblemDetail } from './History'

// An expert who could not read the photo asks for another. The farmer reading
// that answer needs the camera there and then, not a hunt for it.
const t = makeT('en')
let problem: ProblemView

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, problem: async () => problem } }
})

const view = (finalLabel: string, name: string): ProblemView => ({
  id: 7, farm_id: 1, status: 'resolved', severity: 'low', opened_at: '2026-12-01T08:00:00', target: null, name,
  image_url: null, gate_outcome: 'escalate', gate_reason: 'NOT_A_CROP_PHOTO', confidence: 0.2, is_stub: false,
  advisory_source: null, advisory: null, case: null, followup: null,
  expert: { verdict: 'corrected', final_label: finalLabel, expert_name: 'Dr. Kale', notes: null, referred_to_lab: false },
} as ProblemView)

function open() {
  return render(
    <MemoryRouter initialEntries={['/app/history/7']}>
      <FarmerProvider>
        <Routes><Route path="/app/history/:id" element={<ProblemDetail />} /></Routes>
      </FarmerProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => clearCache())

describe('an expert asking for a new photo', () => {
  it('puts the photo tips and the camera beside the answer', async () => {
    problem = view('new_photo', 'Please take another photo')
    open()
    expect(await screen.findByText('Please take another photo')).toBeInTheDocument()
    expect(screen.getByText(t('retakeTips'))).toBeInTheDocument()
    expect(screen.getByRole('link', { name: t('scanRetake') })).toHaveAttribute('href', '/app/scan')
  })

  it('does not offer the camera for any other answer', async () => {
    problem = view('healthy', 'Crop is healthy')
    open()
    expect(await screen.findByText('Crop is healthy')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: t('scanRetake') })).not.toBeInTheDocument()
  })
})
