// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { CaseListItem, CaseQuery } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { Toasts } from '../../ui/Toast'
import Queue from './Queue'

// Triage has keys as well as buttons (a takes a case, s sets it aside), so a
// button taken away from the shared demo officer is only half of it.

const calls = { takeCase: vi.fn(), snoozeCase: vi.fn(), bulkAssign: vi.fn(), newCasesSince: vi.fn() }
let demo = false
let supervisor = true
let answers: Partial<CaseListItem>[] = []
const asked: CaseQuery[] = []

const row = (over: Partial<CaseListItem> = {}) => ({
  id: 5, status: 'open', reason: 'BELOW_GATE', farmer_name: 'Sunita', district: 'Bhandara', crop: 'rice',
  severity: 'medium', photo: null, model_top: null, assigned_to: null, assigned_name: null, respond_by: null,
  handovers: 0, created_at: null, queue_position: 1, farm_id: 1, is_stub: false, ...over,
}) as unknown as CaseListItem
const answer = (id: number, verdict: 'confirmed' | 'corrected', name: string, referred_to_lab = false) => row({
  id, status: 'resolved', farmer_name: 'Ramesh', resolved_at: new Date(Date.now() - 3 * 3.6e6).toISOString(),
  verdict: { verdict, final_label: 'rice_blast', name, by: 'Dr. Kale', referred_to_lab },
})

vi.mock('../../auth/AuthContext', () => ({
  useAuth: () => ({ me: { id: 1, name: 'Dr. Kale', is_demo: demo, profile: { supervisor } } }),
}))
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      cases: async (q: CaseQuery) => { asked.push(q); return q.status === 'resolved' ? answers : [row()] },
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

const show = (at = '/') =>
  render(<MemoryRouter initialEntries={[at]}><Toasts undoLabel="Undo" dismissLabel="Dismiss"><Queue /></Toasts></MemoryRouter>)

async function open(asDemo: boolean, at = '/') {
  demo = asDemo
  show(at)
  await screen.findByText(/#5 · Sunita/)
}

beforeEach(() => {
  clearCache()
  demo = false
  supervisor = true
  asked.length = 0
  answers = [answer(9, 'confirmed', 'Rice blast'), answer(8, 'corrected', 'Brown spot', true)]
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

describe('the answers already given', () => {
  const toAnswer = () => screen.getByRole('tab', { name: /to answer/i })
  const resolved = () => screen.getByRole('tab', { name: /^resolved/i })

  it('are a tab of their own, saying what each case was answered with', async () => {
    await open(false)
    expect(toAnswer()).toHaveAttribute('aria-selected', 'true')
    await userEvent.click(resolved())
    expect(await screen.findByText('Confirmed · Rice blast')).toBeInTheDocument()
    expect(screen.getByText('Corrected · Brown spot')).toBeInTheDocument()
    expect(screen.getByText('sent to a lab')).toBeInTheDocument()
    expect(screen.getByText(/2 answers · 1 confirmed the model · 1 corrected it/)).toBeInTheDocument()
    expect(screen.getAllByText('Answered 3 h ago')).toHaveLength(2)
    expect(asked.at(-1)).toMatchObject({ status: 'resolved', scope: 'mine' })
    expect(screen.queryByText(/Sunita/)).not.toBeInTheDocument()
  })

  it('leave the filters that only mean something for an open case behind', async () => {
    await open(false, '/?overdue=1&sort=newest&crop=rice')
    await userEvent.click(resolved())
    await screen.findByText('Confirmed · Rice blast')
    expect(asked.at(-1)).toMatchObject({ status: 'resolved', overdue: false, sort: 'oldest', crop: 'rice' })
    for (const name of [/past 24 h/i, /set aside/i, /select all/i, /select case/i]) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByRole('combobox', { name: /status/i })).not.toBeInTheDocument()
  })

  it('stay on screen when a filter that matched none of them is cleared', async () => {
    answers = []
    show('/?status=resolved&scope=mine&crop=rice')
    expect(await screen.findByText(/no answers match/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /clear 1 filter/i }))
    expect(await screen.findByText(/cases you answer are listed here/i)).toBeInTheDocument()
    expect(asked.at(-1)).toMatchObject({ status: 'resolved', scope: 'mine', crop: undefined })
  })

  it('are not taken or set aside from the keyboard', async () => {
    show('/?status=resolved&scope=mine')
    await screen.findByText('Confirmed · Rice blast')
    await userEvent.keyboard('jasx')
    expect(calls.takeCase).not.toHaveBeenCalled()
    expect(calls.snoozeCase).not.toHaveBeenCalled()
  })

  it('never pass a full page off as the total', async () => {
    answers = Array.from({ length: 300 }, (_, i) => answer(1000 - i, 'confirmed', 'Rice blast'))
    show('/?status=resolved&scope=mine')
    expect(await screen.findByText(/newest 300 answers/i)).toBeInTheDocument()
    expect(resolved()).toHaveTextContent('300+')
  })

  it('are the whole office\'s for a supervisor who asks, and nobody else', async () => {
    show('/?status=resolved&scope=mine')
    await userEvent.click(await screen.findByRole('button', { name: /whole office/i }))
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ status: 'resolved', scope: 'all' }))
    expect(screen.queryByRole('tab', { name: /resolved by me/i })).not.toBeInTheDocument()
  })

  it('offer an ordinary officer no office-wide list', async () => {
    supervisor = false
    show('/?status=resolved&scope=mine')
    await screen.findByText('Confirmed · Rice blast')
    expect(screen.queryByRole('button', { name: /whole office/i })).not.toBeInTheDocument()
  })
})

it('still finds the cases whose sample is out with a laboratory', async () => {
  await open(false)
  await userEvent.selectOptions(screen.getByRole('combobox', { name: /status/i }), 'pending_lab')
  await waitFor(() => expect(asked.at(-1)).toMatchObject({ status: 'pending_lab' }))
})
