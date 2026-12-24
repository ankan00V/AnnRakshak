import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { CaseListItem } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { Toasts } from '../../ui/Toast'
import Queue from './Queue'

// Triage has keys as well as buttons (a takes a case, s sets it aside), so a
// button taken away from the shared demo officer is only half of it.

const calls = { takeCase: vi.fn(), snoozeCase: vi.fn(), bulkAssign: vi.fn(), newCasesSince: vi.fn() }
let demo = false

vi.mock('../../auth/AuthContext', () => ({
  useAuth: () => ({ me: { id: 1, name: 'Dr. Kale', is_demo: demo, profile: { supervisor: true } } }),
}))
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      cases: async () => [{
        id: 5, status: 'open', reason: 'BELOW_GATE', farmer_name: 'Sunita', district: 'Bhandara', crop: 'rice',
        severity: 'medium', photo: null, model_top: null, assigned_to: null, assigned_name: null, respond_by: null,
        handovers: 0, created_at: null, queue_position: 1, farm_id: 1, is_stub: false,
      }] as unknown as CaseListItem[],
      caseCounts: async () => ({ sla_hours: 24 }),
      officers: async () => [],
      caseBundle: () => new Promise(() => undefined),   // the list is what is under test
      takeCase: async (...a: unknown[]) => calls.takeCase(...a),
      snoozeCase: async (...a: unknown[]) => calls.snoozeCase(...a),
      newCasesSince: async (...a: unknown[]) => calls.newCasesSince(...a) ?? { new_cases: 0 },
      bulkAssign: async (...a: unknown[]) => calls.bulkAssign(...a),
    },
  }
})

async function open(asDemo: boolean, at = '/') {
  demo = asDemo
  render(<MemoryRouter initialEntries={[at]}><Toasts undoLabel="Undo" dismissLabel="Dismiss"><Queue /></Toasts></MemoryRouter>)
  await screen.findByText(/#5 · Sunita/)
}

beforeEach(() => {
  clearCache()
  Object.values(calls).forEach((f) => f.mockReset())
})

describe('the queue', () => {
  it('takes and sets aside a case from the keyboard for an officer', async () => {
    await open(false)
    await userEvent.keyboard('jas')
    await waitFor(() => expect(calls.takeCase).toHaveBeenCalledWith(5))
    expect(calls.snoozeCase).toHaveBeenCalledWith(5, 24)
  })

  it('moves nothing for the shared demo officer, by key or in bulk', async () => {
    await open(true)
    await userEvent.keyboard('jas')
    await userEvent.click(screen.getByRole('button', { name: /select case/i }))
    expect(screen.getByRole('link', { name: /register as an officer/i })).toHaveAttribute('href', '/signup/expert')
    expect(screen.queryByRole('button', { name: /freest/i })).not.toBeInTheDocument()
    for (const f of Object.values(calls)) expect(f).not.toHaveBeenCalled()
  })

  it('counts what is new under the filters on screen', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      await open(false, '/?district=Bhandara&crop=rice')
      await vi.advanceTimersByTimeAsync(31_000)
      expect(calls.newCasesSince).toHaveBeenCalledWith(5, expect.objectContaining({ district: 'Bhandara', crop: 'rice' }))
    } finally {
      vi.useRealTimers()
    }
  })
})
