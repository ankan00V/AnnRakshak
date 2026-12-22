import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { ProblemView } from '../../api/types'
import { FarmerProvider } from '../FarmerContext'
import { ProblemDetail } from './History'

// What a farmer is owed once their sample is referred: the place, a number
// their thumb can press, and the steps for packing it — on the screen, not
// behind a tap. The old screen showed them the words "Sent to a laboratory".

const referred = (over: Partial<ProblemView['lab_referral']> = {}): ProblemView => ({
  id: 1, farm_id: 1, status: 'open', severity: 'medium', opened_at: null, target: 'rice_blast',
  name: 'Rice blast', image_url: null, gate_outcome: 'escalate', gate_reason: 'BELOW_GATE',
  confidence: 0.4, is_stub: false, advisory_source: null, advisory: null, case: null,
  expert: {
    verdict: 'confirmed', final_label: 'rice_blast', expert_name: 'Dr. Kale',
    notes: null, referred_to_lab: true,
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

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, farms: async () => [], problem: async () => problem } }
})

let problem: ProblemView = referred()

function show(p: ProblemView) {
  problem = p
  return render(
    <MemoryRouter initialEntries={['/app/history/1']}>
      <FarmerProvider><ProblemDetail /></FarmerProvider>
    </MemoryRouter>,
  )
}

describe('a sample referred to a plant clinic', () => {
  it('names the clinic, its address and a number to ring', async () => {
    show(referred())
    expect(await screen.findByText('Krishi Vigyan Kendra, Sakoli')).toBeInTheDocument()
    expect(screen.getByText(/Agricultural Research Station, Sakoli/)).toBeInTheDocument()
    const call = screen.getByRole('link', { name: /07186-236343/ })
    expect(call).toHaveAttribute('href', 'tel:07186236343')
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
