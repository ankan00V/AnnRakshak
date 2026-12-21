import { useEffect } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { DiagnoseResult, Farm, GateOutcome } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { makeT } from '../../lib/i18n'
import { FarmerProvider, useFarmer } from '../FarmerContext'
import Result from './Result'

const t = makeT('en')
const problemResult = vi.fn()
const createFarm = vi.fn()
const farms = vi.fn()

// "Never a confident wrong answer" and "labelled stub" are the two promises
// this screen keeps. Advice belongs to one gate outcome only, and a stub must
// never look like a diagnosis.
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: (...a: unknown[]) => farms(...a),
      problemResult: (...a: unknown[]) => problemResult(...a),
      createFarm: (...a: unknown[]) => createFarm(...a),
      crops: async () => [
        { id: 'rice', name: 'Rice', photo_diagnosis: true, nursery_days: 21, stages: [] },
        { id: 'maize', name: 'Maize', photo_diagnosis: true, nursery_days: 0, stages: [] },
      ],
    },
  }
})

const result = (outcome: GateOutcome, over: Partial<DiagnoseResult> = {}): DiagnoseResult => ({
  problem_id: 1, image_url: null, is_stub: false, model_version: 'test',
  gate: {
    outcome, reason: 'OK', confidence: 0.91, threshold: 0.7,
    alternatives: [{ id: 'rice_blast', name: 'Rice blast', confidence: 0.91 }],
  },
  message: 'A message for this outcome.',
  clarify: { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] },
  advisory: {
    target: 'rice_blast', name: 'Rice blast', signature: 'Spindle lesions with grey centres',
    what_to_check: 'Check the upper leaves of 10 plants.', what_to_avoid: [],
    ladder: [], expert_trigger: '', citations: [], icar_options: [],
  },
  ...over,
} as unknown as DiagnoseResult)

function Seed({ r }: { r: DiagnoseResult }) {
  const { setResult } = useFarmer()
  useEffect(() => { setResult(r) }, [r, setResult])
  return null
}

beforeEach(() => {
  clearCache()
  problemResult.mockReset()
  problemResult.mockResolvedValue({})
  createFarm.mockReset()
  farms.mockReset()
  farms.mockResolvedValue([])
})

function show(r: DiagnoseResult) {
  return render(
    <MemoryRouter>
      <FarmerProvider><Seed r={r} /><Result /></FarmerProvider>
    </MemoryRouter>,
  )
}

describe('what the confidence gate is allowed to show', () => {
  it('gives the advisory when the gate says advise', async () => {
    show(result('advise'))
    expect(await screen.findByText('Rice blast')).toBeInTheDocument()
    expect(screen.getByText(/spindle lesions/i)).toBeInTheDocument()
  })

  it.each<GateOutcome>(['clarify', 'escalate', 'retake'])(
    'shows no advisory when the gate says %s', async (outcome) => {
      // The advisory object is present on the result either way — the gate,
      // not the payload, decides whether a farmer is told to act on it.
      show(result(outcome))
      // Every outcome renders the way back, so that is what says the screen
      // has settled — each branch below it shows something different.
      await screen.findByRole('button', { name: /back|पीछे|मागे/i })
      expect(screen.queryByText(/spindle lesions/i)).not.toBeInTheDocument()
    },
  )

  it('marks a stub model, so a demo never reads as a diagnosis', async () => {
    show(result('advise', { is_stub: true, image_url: '/media/x.jpg' }))
    const banner = await screen.findByText(/demo|stub/i)
    expect(banner).toBeInTheDocument()
    // Readable in sunlight: dark on ochre (5.4:1), not white on it (3:1).
    expect(banner).toHaveClass('text-soil-dark')
    expect(banner).not.toHaveClass('text-white')
  })
})

describe('a result that outlives the tab', () => {
  function at(path: string) {
    return render(
      <MemoryRouter initialEntries={[path]}>
        <FarmerProvider>
          <Routes>
            <Route path="/app/result" element={<Result />} />
            <Route path="/app/result/:id" element={<Result />} />
            <Route path="/app/history" element={<p>history list</p>} />
          </Routes>
        </FarmerProvider>
      </MemoryRouter>,
    )
  }

  it('fetches the advice again after a reload, rather than saying nothing was found', async () => {
    problemResult.mockResolvedValue(result('advise', { problem_id: 42 }))
    at('/app/result/42')
    expect(await screen.findByText(/spindle lesions/i)).toBeInTheDocument()
    expect(problemResult).toHaveBeenCalledWith(42, 'en')
    expect(screen.queryByText(t('noProblems'))).not.toBeInTheDocument()
  })

  it('says it could not fetch the result, with a retry, when there is no signal', async () => {
    problemResult.mockRejectedValue(new ApiError(0, 'offline'))
    at('/app/result/42')
    expect(await screen.findByText(t('offline'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('retry') })).toBeInTheDocument()
  })

  it('sends a bare /app/result with nothing in hand to the list of checks', async () => {
    at('/app/result')
    expect(await screen.findByText('history list')).toBeInTheDocument()
  })
})

describe('adding the crop the photo shows as a new field', () => {
  const maize = {
    id: 3, farmer_name: 'Asha', lang: 'en', crop: 'maize', district: 'Bhandara', village: 'Lakhni',
    state: 'Maharashtra', irrigation: 'borewell', lat: 21.1, lon: 79.6,
  } as Farm
  const mismatch = () => result('escalate', {
    problem_id: 9, image_url: '/media/x.jpg',
    gate: {
      outcome: 'escalate', reason: 'CROP_MISMATCH', confidence: 0.9, threshold: 0.7,
      alternatives: [{ id: 'rice_blast', crop: 'rice', name: 'Rice blast', confidence: 0.9 }],
    },
  } as Partial<DiagnoseResult>)

  it('asks whether a rice date is the sowing or the planting out, and keeps the field\'s state and watering', async () => {
    farms.mockResolvedValue([maize])
    createFarm.mockRejectedValue(new ApiError(422, '[{"type":"missing","loc":["body","lat"]}]'))
    show(mismatch())
    await userEvent.click(await screen.findByRole('button', { name: t('mismatchAddField').replace('{crop}', 'Rice') }))
    const save = screen.getByRole('button', { name: t('mismatchAddAndCheck') })
    expect(save).toBeDisabled()   // no date yet, and not said which date it is
    await userEvent.click(screen.getByRole('button', { name: t('dateBasisTransplanted') }))
    fireEvent.change(screen.getByLabelText(t('transplantDate')), { target: { value: '2026-07-01' } })
    expect(save).toBeEnabled()
    await userEvent.click(save)
    expect(createFarm).toHaveBeenCalledWith(expect.objectContaining({
      crop: 'rice', date_basis: 'transplanted', sowing_date: '2026-07-01', state: 'Maharashtra', irrigation: 'borewell',
    }))
    // The server's validation list never reaches the farmer.
    expect(await screen.findByText(t('errGeneric'))).toBeInTheDocument()
    expect(screen.queryByText(/"type"/)).not.toBeInTheDocument()
  })
})
