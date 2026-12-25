// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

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

// What a farmer is owed once their sample is referred: the place, a number
// their thumb can press, and the steps for packing it — on the screen, not
// behind a tap. The old screen showed them the words "Sent to a laboratory".

const referred = (over: Partial<ProblemView['lab_referral']> = {}): ProblemView => ({
  id: 1, farm_id: 1, status: 'open', severity: 'medium', opened_at: null, target: 'rice_blast',
  name: 'Rice blast', image_url: null, gate_outcome: 'escalate', gate_reason: 'BELOW_GATE',
  confidence: 0.4, is_stub: false, advisory_source: null, advisory: null,
  case: { id: 4127, status: 'pending_lab', reason: 'BELOW_GATE' },
  expert: {
    verdict: 'confirmed', final_label: 'rice_blast', expert_name: 'Dr. Kale',
    by_laboratory: false, notes: null, referred_to_lab: true,
  },
  lab_referral: {
    id: 1, status: 'pending',
    lab: {
      id: 'kvk_sakoli', kind: 'kvk', name: 'Krishi Vigyan Kendra, Sakoli', district: 'Bhandara',
      address: 'KVK, Agricultural Research Station, Sakoli, Dist. Bhandara',
      phone: '07186-236343', email: null, source: 'pdkv.ac.in', university: null, in_district: true,
    },
    referred_by: 'Dr. Kale', referred_at: null,
    sampling_steps: ['Cut 4 to 5 affected leaves.', 'Wrap the sample in dry newspaper.'],
    result_label: null, result_name: null, result_notes: null, result_notes_translated: false,
    result_by: null, result_at: null,
    ...over,
  },
  followup: null,
} as unknown as ProblemView)

function show(p: ProblemView) {
  problem.mockResolvedValue(p)
  return open(1)
}

describe('a sample referred to a plant clinic', () => {
  it('names the clinic, its address and a number to ring', async () => {
    show(referred())
    expect(await screen.findByText('Krishi Vigyan Kendra, Sakoli')).toBeInTheDocument()
    expect(screen.getByText(/Agricultural Research Station, Sakoli/)).toBeInTheDocument()
    const call = screen.getByRole('link', { name: /07186-236343/ })
    expect(call).toHaveAttribute('href', 'tel:07186236343')
  })

  it('gives the district and says to ring first when the clinic lists no address', async () => {
    const lab = { ...referred().lab_referral!.lab!, name: 'Krishi Vigyan Kendra, Pal', district: 'Jalgaon', address: null }
    show(referred({ lab }))
    expect(await screen.findByText('Krishi Vigyan Kendra, Pal')).toBeInTheDocument()
    expect(screen.getByText(/District: Jalgaon/)).toBeInTheDocument()
    expect(screen.getByText(/ring and ask the way/i)).toBeInTheDocument()
  })

  it('shows the case number the steps ask for while the sample is awaited, and not after', async () => {
    const { unmount } = show(referred())
    expect(await screen.findByText('Case number 4127')).toBeInTheDocument()
    unmount()
    clearCache()
    show(referred({ status: 'result_recorded', result_name: 'Rice blast', result_label: 'rice_blast' }))
    expect(await screen.findByText('Laboratory result')).toBeInTheDocument()
    expect(screen.queryByText('Case number 4127')).not.toBeInTheDocument()
  })

  it('credits the laboratory, not the officer it overruled', async () => {
    const p = referred({ status: 'result_recorded', result_label: 'rice_blast', result_name: 'Rice blast' })
    show({ ...p, expert: { ...p.expert!, verdict: 'corrected', by_laboratory: true, expert_name: 'Krishi Vigyan Kendra, Sakoli' } })
    expect((await screen.findAllByText('Laboratory result')).length).toBeGreaterThan(0)
    expect(screen.queryByText('Expert verdict')).not.toBeInTheDocument()
    expect(screen.queryByText('Advised by expert')).not.toBeInTheDocument()
  })

  it('says an expert is awaited when a crop got worse after the verdict', async () => {
    const p = referred({ status: 'result_recorded', result_label: 'rice_blast', result_name: 'Rice blast' })
    show({ ...p, case: { ...p.case!, status: 'open', queue_position: 1 } })
    expect((await screen.findAllByText('Waiting for expert')).length).toBe(2)   // the pill and the card
  })

  it('puts the sampling steps on the screen rather than behind a tap', async () => {
    show(referred())
    expect(await screen.findByText('Cut 4 to 5 affected leaves.')).toBeInTheDocument()
    expect(screen.getByText('Wrap the sample in dry newspaper.')).toBeInTheDocument()
  })

  it('shows the result, and no sampling steps, once the laboratory has answered', async () => {
    show(referred({
      status: 'result_recorded', result_label: 'rice_blast', result_name: 'Rice blast',
      result_notes: 'Pyricularia confirmed on culture.', sampling_steps: [],
      result_by: 'Dr. Kale', result_at: null,
    }))
    expect(await screen.findByText('Pyricularia confirmed on culture.')).toBeInTheDocument()
    expect(screen.queryByText('Cut 4 to 5 affected leaves.')).not.toBeInTheDocument()
  })

  it('stops asking for a sample that was withdrawn', async () => {
    show(referred({ status: 'cancelled' }))
    expect(await screen.findByRole('heading', { name: 'Rice blast' })).toBeInTheDocument()
    expect(screen.queryByText('Krishi Vigyan Kendra, Sakoli')).not.toBeInTheDocument()
    expect(screen.queryByText('Cut 4 to 5 affected leaves.')).not.toBeInTheDocument()
  })

  it('falls back to the university office when the centre publishes no number', async () => {
    show(referred({
      lab: {
        id: 'kvk_buldhana', kind: 'kvk', name: 'Krishi Vigyan Kendra, Buldhana', district: 'Buldhana',
        address: 'KVK, Tq. Dist. Buldhana', phone: null, email: null, source: 'pdkv.ac.in',
        university: {
          name: 'Dr. Panjabrao Deshmukh Krishi Vidyapeeth, Akola', phone: '0724-2258372',
          email: null, address: 'Akola 444104',
        },
        in_district: true,
      },
    }))
    expect(await screen.findByRole('link', { name: /0724-2258372/ })).toBeInTheDocument()
  })
})
