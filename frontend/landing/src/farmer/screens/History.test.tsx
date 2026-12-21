import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { ProblemView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider } from '../FarmerContext'
import { ProblemDetail } from './History'

// Doubt about the AI's advice comes later, not on the result screen. The way
// to an expert has to be on the problem itself.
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

const advised = (over: Partial<ProblemView> = {}): ProblemView => ({
  id: 5, farm_id: 7, status: 'open', severity: 'medium', opened_at: '2026-12-20T09:00:00',
  target: 'rice_blast', name: 'Rice blast', image_url: null, gate_outcome: 'advise', gate_reason: 'OK',
  confidence: 0.9, is_stub: false, advisory_source: 'model', advisory: null, case: null, expert: null,
  followup: null, ...over,
}) as ProblemView

function open() {
  return render(
    <MemoryRouter initialEntries={['/app/history/5']}>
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

describe('asking an expert from a problem the AI advised on', () => {
  it('sends it to an expert and then shows it waiting in the queue', async () => {
    problem.mockResolvedValueOnce(advised())
      .mockResolvedValue(advised({ case: { id: 11, status: 'open', queue_position: 2, eta_minutes: 40 } as ProblemView['case'] }))
    escalate.mockResolvedValue({ case: { id: 11 }, message: '' })
    open()
    await userEvent.click(await screen.findByRole('button', { name: t('askExpert') }))
    expect(escalate).toHaveBeenCalledWith(5, 'en')
    expect((await screen.findAllByText(t('awaitingExpert'))).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: t('askExpert') })).not.toBeInTheDocument()
  })

  it('says so when the request did not go, and keeps the button', async () => {
    problem.mockResolvedValue(advised())
    escalate.mockRejectedValue(new ApiError(0, 'offline'))
    open()
    await userEvent.click(await screen.findByRole('button', { name: t('askExpert') }))
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('askExpert') })).toBeInTheDocument()
  })

  it('is not offered once an expert has answered, or for a resolved problem', async () => {
    problem.mockResolvedValue(advised({ status: 'resolved' }))
    open()
    await screen.findByText('Rice blast')
    expect(screen.queryByRole('button', { name: t('askExpert') })).not.toBeInTheDocument()
  })
})
