import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { Farm, Home } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import Scan from './Scan'

// One photo, one problem. An upload that times out on a slow link may still
// have reached the server, so the first send must already carry the name the
// outbox will resend it under — otherwise the server sees two photos.
const diagnose = vi.fn()
const queuePhoto = vi.fn()
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [{ id: 7, read_only: false }] as Farm[],
      home: async () => ({ farm: { id: 7, is_demo: false, photo_diagnosis: true }, model: { is_stub: false } }) as unknown as Home,
      samples: async () => [],
      diagnose: (...a: unknown[]) => diagnose(...a),
    },
  }
})
vi.mock('../../lib/outbox', async (orig) => {
  const real = await orig<typeof import('../../lib/outbox')>()
  return { ...real, pendingPhotos: async () => [], queuePhoto: (...a: unknown[]) => queuePhoto(...a) }
})

beforeEach(() => {
  diagnose.mockReset()
  queuePhoto.mockReset()
  clearCache()
  localStorage.setItem('ar.farm', '7')
})

async function photograph(container: HTMLElement) {
  const input = container.querySelector('input[type=file][capture]') as HTMLInputElement
  fireEvent.change(input, { target: { files: [new File(['leaf'], 'leaf.jpg', { type: 'image/jpeg' })] } })
  return screen.findByRole('button', { name: /check/i })
}

describe('a photo whose upload is lost', () => {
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
