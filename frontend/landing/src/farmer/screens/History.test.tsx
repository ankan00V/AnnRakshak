import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { ProblemView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import { ProblemDetail } from './History'

const t = makeT('en')
const problem = vi.fn()
const escalate = vi.fn()

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [],
      problem: (...a: unknown[]) => problem(...a),
      escalate: (...a: unknown[]) => escalate(...a),
    },
  }
})

function open(id: number) {
  return render(
    <MemoryRouter initialEntries={[`/app/history/${id}`]}>
      <FarmerProvider>
        <Routes><Route path="/app/history/:id" element={<ProblemDetail />} /></Routes>
      </FarmerProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  clearCache()
  problem.mockReset()
  escalate.mockReset()
})

// An expert who could not read the photo asks for another. The farmer reading
// that answer needs the camera there and then, not a hunt for it.
const answered = (finalLabel: string, name: string): ProblemView => ({
  id: 7, farm_id: 1, status: 'resolved', severity: 'low', opened_at: '2026-12-01T08:00:00', target: null, name,
  image_url: null, gate_outcome: 'escalate', gate_reason: 'NOT_A_CROP_PHOTO', confidence: 0.2, is_stub: false,
  advisory_source: null, advisory: null, case: null, followup: null,
  expert: { verdict: 'corrected', final_label: finalLabel, expert_name: 'Dr. Kale', notes: null, referred_to_lab: false },
} as ProblemView)

describe('an expert asking for a new photo', () => {
  it('puts the photo tips and the camera beside the answer', async () => {
    problem.mockResolvedValue(answered('new_photo', 'Please take another photo'))
    open(7)
    expect(await screen.findByText('Please take another photo')).toBeInTheDocument()
    expect(screen.getByText(t('retakeTips'))).toBeInTheDocument()
    expect(screen.getByRole('link', { name: t('scanRetake') })).toHaveAttribute('href', '/app/scan')
  })

  it('does not offer the camera for any other answer', async () => {
    problem.mockResolvedValue(answered('healthy', 'Crop is healthy'))
    open(7)
    expect(await screen.findByText('Crop is healthy')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: t('scanRetake') })).not.toBeInTheDocument()
  })
})

// Doubt about the AI's advice comes later, not on the result screen. The way
// to an expert has to be on the problem itself.
const advised = (over: Partial<ProblemView> = {}): ProblemView => ({
  id: 5, farm_id: 7, status: 'open', severity: 'medium', opened_at: '2026-12-20T09:00:00',
  target: 'rice_blast', name: 'Rice blast', image_url: null, gate_outcome: 'advise', gate_reason: 'OK',
  confidence: 0.9, is_stub: false, advisory_source: 'model', advisory: null, case: null, expert: null,
  followup: null, ...over,
}) as ProblemView

describe('asking an expert from a problem the AI advised on', () => {
  it('sends it to an expert and then shows it waiting in the queue', async () => {
    problem.mockResolvedValueOnce(advised())
      .mockResolvedValue(advised({ case: {
      id: 11, status: 'open', reason: 'farmer_request', queue_position: 2, assigned_to: null, assigned_name: null,
      respond_by: null, handovers: 0,
    } }))
    escalate.mockResolvedValue({ case: { id: 11 }, message: '' })
    open(5)
    await userEvent.click(await screen.findByRole('button', { name: t('askExpert') }))
    expect(escalate).toHaveBeenCalledWith(5, 'en')
    expect((await screen.findAllByText(t('awaitingExpert'))).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: t('askExpert') })).not.toBeInTheDocument()
  })

  it('says so when the request did not go, and keeps the button', async () => {
    problem.mockResolvedValue(advised())
    escalate.mockRejectedValue(new ApiError(0, 'offline'))
    open(5)
    await userEvent.click(await screen.findByRole('button', { name: t('askExpert') }))
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('askExpert') })).toBeInTheDocument()
  })

  it('is not offered once an expert has answered, or for a resolved problem', async () => {
    problem.mockResolvedValue(advised({ status: 'resolved' }))
    open(5)
    await screen.findByText('Rice blast')
    expect(screen.queryByRole('button', { name: t('askExpert') })).not.toBeInTheDocument()
  })
})
