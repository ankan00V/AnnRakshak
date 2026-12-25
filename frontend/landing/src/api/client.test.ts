// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { ApiError, PATIENT_UPLOAD_TIMEOUT_MS, api } from './client'

// The outbox sends a photo that carries its own reference, so waiting longer
// on a slow upload is safe; giving up early only uploads it all again.
describe('how long a photo upload is waited on', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  const hang = () => vi.stubGlobal('fetch', vi.fn((_: string, init: RequestInit) => new Promise((_r, reject) => {
    init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
  })))

  it('gives a farmer watching the screen a minute', async () => {
    vi.useFakeTimers()
    hang()
    const sent = api.diagnose(7, new Blob(['x']), 'en', undefined, 'ref-00000001').catch((e) => e)
    await vi.advanceTimersByTimeAsync(60_001)
    expect(await sent).toBeInstanceOf(ApiError)
  })

  it('gives the outbox three minutes', async () => {
    vi.useFakeTimers()
    hang()
    let done = false
    const sent = api.diagnose(7, new Blob(['x']), 'en', undefined, 'ref-00000001', { patient: true })
      .catch((e) => e).finally(() => { done = true })
    await vi.advanceTimersByTimeAsync(60_001)
    expect(done).toBe(false)
    await vi.advanceTimersByTimeAsync(PATIENT_UPLOAD_TIMEOUT_MS - 60_000)
    expect(await sent).toBeInstanceOf(ApiError)
  })
})
