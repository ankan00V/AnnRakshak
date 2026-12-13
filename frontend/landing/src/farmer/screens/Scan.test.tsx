import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { DiagnoseResult, Farm, Home, SamplePhoto } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider, useFarmer } from '../FarmerContext'
import Scan from './Scan'

// A shared demo field takes no photo of anyone's, so its Scan screen is the
// sample strip. These tests hold the three things that strip promised and did
// not do: every photo opens an answer, it is named in the farmer's own words,
// and it is credited to the set it really came from.
const example = vi.fn()
const diagnose = vi.fn()
const samples = vi.fn()
let farmRows: Partial<Farm>[] = []

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => farmRows as Farm[],
      home: async () => ({ problems: [], model: { is_stub: false }, farm: farmRows[0] }) as unknown as Home,
      samples: (...a: unknown[]) => samples(...a),
      example: (...a: unknown[]) => example(...a),
      diagnose: (...a: unknown[]) => diagnose(...a),
    },
  }
})

const COTTON: SamplePhoto[] = [
  { url: '/samples-more/cotton_orig/cotton_bacterial_blight/a.jpg', true_class: 'cotton_bacterial_blight',
    name: 'Bacterial blight', source: 'cotton_orig', source_name: 'Cotton leaves', expected: 'clarify' },
  { url: '/samples-extra/crops_mix/cotton_leaf_curl/b.jpg', true_class: 'cotton_leaf_curl',
    name: 'Leaf curl virus', source: 'crops_mix', source_name: 'Crops mix', expected: null },
]

/** Where the app lands after a sample is opened: what it was handed. */
function ResultProbe() {
  const { result } = useFarmer()
  return <p>opened {result?.example?.url} saved as {String(result?.problem_id)}</p>
}

function show() {
  localStorage.setItem('ar.farm', '3')
  return render(
    <MemoryRouter initialEntries={['/app/scan']}>
      <FarmerProvider>
        <Routes>
          <Route path="/app/scan" element={<Scan />} />
          <Route path="/app/result" element={<ResultProbe />} />
        </Routes>
      </FarmerProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  example.mockReset()
  diagnose.mockReset()
  samples.mockReset().mockResolvedValue(COTTON)
  farmRows = [{ id: 3, crop: 'cotton', is_demo: true, read_only: true }]
  clearCache()
})

describe('the sample photos on a shared demo field', () => {
  it('names each photo from the knowledge base, for the eye and for a screen reader', async () => {
    show()
    expect(await screen.findByText('Bacterial blight')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Leaf curl virus' })).toBeInTheDocument()
    // The model's class id was the caption: snake_case, English in every language.
    expect(screen.queryByText(/^bacterial blight$/)).not.toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /cotton_/ })).not.toBeInTheDocument()
    expect(samples).toHaveBeenCalledWith('cotton', 'en')
  })

  it('credits the sets the photos came from, and never calls cotton photos ICAR', async () => {
    show()
    expect(await screen.findByText('Photo sets: Cotton leaves, Crops mix')).toBeInTheDocument()
    expect(screen.queryByText(/ICAR/)).not.toBeInTheDocument()
  })

  it('opens a tapped photo as an unsaved example, and never as a photo of the field', async () => {
    const r = { problem_id: null, example: { url: COTTON[0].url, source_name: 'Cotton leaves', true_name: 'Bacterial blight' } }
    example.mockResolvedValue(r as unknown as DiagnoseResult)
    show()
    const photo = await screen.findByRole('img', { name: 'Bacterial blight' })
    await userEvent.click(photo.closest('button')!)
    expect(await screen.findByText(`opened ${COTTON[0].url} saved as null`)).toBeInTheDocument()
    expect(example).toHaveBeenCalledWith(3, COTTON[0].url, 'en')
    expect(diagnose).not.toHaveBeenCalled()
  })

  it('says what went wrong when the example cannot be checked, and stays on the strip', async () => {
    example.mockRejectedValue(new Error('the server is down'))
    show()
    const photo = await screen.findByRole('img', { name: 'Leaf curl virus' })
    await userEvent.click(photo.closest('button')!)
    expect(await screen.findByText(/the server is down/)).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Leaf curl virus' })).toBeInTheDocument()
  })
})
