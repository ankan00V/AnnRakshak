// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { DiagnoseResult, Farm, Home, SamplePhoto } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider, useFarmer } from '../FarmerContext'
import Scan from './Scan'

const example = vi.fn()
const diagnose = vi.fn()
const samples = vi.fn()
const queuePhoto = vi.fn()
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
vi.mock('../../lib/outbox', async (orig) => {
  const real = await orig<typeof import('../../lib/outbox')>()
  return { ...real, pendingPhotos: async () => [], queuePhoto: (...a: unknown[]) => queuePhoto(...a) }
})

beforeEach(() => {
  example.mockReset()
  diagnose.mockReset()
  queuePhoto.mockReset()
  samples.mockReset().mockResolvedValue([])
  clearCache()
})

// A shared demo field takes no photo of anyone's, so its Scan screen is the
// sample strip. These tests hold the three things that strip promised and did
// not do: every photo opens an answer, it is named in the farmer's own words,
// and it is credited to the set it really came from.
describe('the sample photos on a shared demo field', () => {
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
    samples.mockResolvedValue(COTTON)
    farmRows = [{ id: 3, crop: 'cotton', is_demo: true, read_only: true }]
  })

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

// One photo, one problem. An upload that times out on a slow link may still
// have reached the server, so the first send must already carry the name the
// outbox will resend it under — otherwise the server sees two photos.
describe('a photo whose upload is lost', () => {
  beforeEach(() => {
    farmRows = [{ id: 7, crop: 'rice', is_demo: false, read_only: false, photo_diagnosis: true }]
    localStorage.setItem('ar.farm', '7')
  })

  async function photograph(container: HTMLElement) {
    const input = container.querySelector('input[type=file][capture]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['leaf'], 'leaf.jpg', { type: 'image/jpeg' })] } })
    return screen.findByRole('button', { name: /check/i })
  }

  it('is kept under the same name its first send carried', async () => {
    diagnose.mockRejectedValue(new ApiError(0, 'offline'))
    queuePhoto.mockResolvedValue({})
    const { container } = render(<MemoryRouter><FarmerProvider><Scan /></FarmerProvider></MemoryRouter>)
    fireEvent.click(await photograph(container))
    await waitFor(() => expect(queuePhoto).toHaveBeenCalledOnce(), { timeout: 4000 })
    const sentAs = diagnose.mock.calls[0][4]
    expect(typeof sentAs).toBe('string')
    expect(sentAs.length).toBeGreaterThanOrEqual(8)
    expect(queuePhoto.mock.calls[0][3]).toBe(sentAs)
  })

  it('is sent again under the same name when the farmer taps check twice', async () => {
    diagnose.mockRejectedValue(new ApiError(503, 'busy'))
    const { container } = render(<MemoryRouter><FarmerProvider><Scan /></FarmerProvider></MemoryRouter>)
    const check = await photograph(container)
    fireEvent.click(check)
    await waitFor(() => expect(diagnose).toHaveBeenCalledTimes(1))
    fireEvent.click(await screen.findByRole('button', { name: /check/i }, { timeout: 4000 }))
    await waitFor(() => expect(diagnose).toHaveBeenCalledTimes(2))
    expect(diagnose.mock.calls[0][4]).toEqual(expect.any(String))
    expect(diagnose.mock.calls[1][4]).toBe(diagnose.mock.calls[0][4])
  })
})
