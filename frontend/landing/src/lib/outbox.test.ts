// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { DiagnoseResult } from '../api/types'
import { BACKOFF_MAX_MS, BACKOFF_MS, EVENT, KEEP_MS, LEASE_MS, backoffMs, clearOutbox, flush, inMemory, keepAfter, pendingPhotos, queuePhoto, setStore, startOutbox, type OutboxChange, type Queued } from './outbox'

// A photograph taken where the signal gives out must survive until there is
// signal again, be sent exactly once, and stop being kept when the server has
// refused it for good or it has grown too old to describe the field.

const photo = () => new Blob(['jpeg'], { type: 'image/jpeg' })
const answer = (id: number) => ({ problem_id: id, message: 'Rice blast' }) as unknown as DiagnoseResult
const offline = () => Object.assign(new Error('offline'), { status: 0 })
const refused = (status: number) => Object.assign(new Error('refused'), { status })

beforeEach(() => setStore(inMemory()))
afterEach(() => setStore(null))

describe('photos waiting for signal', () => {
  it('keeps a photo and sends it once the connection is back', async () => {
    await queuePhoto(7, photo(), 'mr', 'p1')
    expect((await pendingPhotos(7)).map((q) => q.id)).toEqual(['p1'])

    const send = vi.fn(async (q: Queued) => answer(q.farmId))
    const sent = await flush(send)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send.mock.calls[0][0]).toMatchObject({ id: 'p1', farmId: 7, lang: 'mr' })
    expect(sent.map((s) => s.result.problem_id)).toEqual([7])
    expect(await pendingPhotos()).toEqual([])
  })

  it('stops at the first sign there is still no signal, and keeps every photo', async () => {
    await queuePhoto(7, photo(), 'en', 'a')
    await queuePhoto(7, photo(), 'en', 'b')
    const send = vi.fn(async () => { throw offline() })
    expect(await flush(send)).toEqual([])
    expect(send).toHaveBeenCalledTimes(1)          // did not fail the second one too
    const left = await pendingPhotos()
    expect(left.map((q) => [q.id, q.tries, q.lease])).toEqual([['a', 1, 0], ['b', 0, 0]])
  })

  it('drops a photo the server refused for good, and keeps one it was only too busy for', async () => {
    await queuePhoto(7, photo(), 'en', 'gone')
    await queuePhoto(7, photo(), 'en', 'busy')
    await flush(async (q) => { throw refused(q.id === 'gone' ? 404 : 503) })
    expect((await pendingPhotos()).map((q) => q.id)).toEqual(['busy'])
    expect([0, 401, 408, 429, 500, 503].every((s) => keepAfter({ status: s }))).toBe(true)
    expect([400, 403, 404, 413, 422].some((s) => keepAfter({ status: s }))).toBe(false)
  })

  it('keeps every photo when the session has run out, and sends them after the next sign-in', async () => {
    // A session lasts a day and a photo is kept for three: a farmer offline
    // for longer than a day lost the photo at the first reconnection, before
    // there was any chance to sign in.
    await queuePhoto(7, photo(), 'mr', 'a')
    await queuePhoto(7, photo(), 'mr', 'b')
    const dropped: OutboxChange[] = []
    const on = (e: Event) => {
      const change = (e as CustomEvent<OutboxChange>).detail
      if (change.dropped) dropped.push(change)
    }
    window.addEventListener(EVENT, on)
    try {
      const expired = vi.fn(async () => { throw refused(401) })
      expect(await flush(expired)).toEqual([])
      expect(expired).toHaveBeenCalledTimes(1)      // the second would be answered the same
      // Lease given back, and not counted as a bad link: nothing to wait out.
      expect((await pendingPhotos()).map((q) => [q.id, q.tries, q.lease, q.lastTry]))
        .toEqual([['a', 0, 0, undefined], ['b', 0, 0, undefined]])
      expect(dropped).toEqual([])

      const send = vi.fn(async (q: Queued) => answer(q.farmId))
      const stop = startOutbox(send)                // the app, opened by the sign-in
      try {
        await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(2))
        await vi.waitFor(async () => expect(await pendingPhotos()).toEqual([]))
      } finally {
        stop()
      }
    } finally {
      window.removeEventListener(EVENT, on)
    }
  })

  it('does not bring back a photo the log-out cleared while it was being sent', async () => {
    await queuePhoto(7, photo(), 'mr', 'left')
    await flush(async () => {
      await clearOutbox()                           // the farmer logs out mid-upload
      throw refused(401)
    })
    expect(await pendingPhotos()).toEqual([])
  })

  it('never sends the same photo twice when two senders run at once', async () => {
    // The open app and the service worker can both wake up on the same
    // reconnection. The lease is what keeps one plant from becoming two cases.
    await queuePhoto(7, photo(), 'en', 'once')
    let release: () => void = () => undefined
    const slow = vi.fn((q: Queued) => new Promise<DiagnoseResult>((r) => { release = () => r(answer(q.farmId)) }))
    const first = flush(slow)
    const second = flush(slow)                      // the same flight, not a second one
    expect(second).toBe(first)
    await vi.waitFor(() => expect(slow).toHaveBeenCalledTimes(1))
    release()
    await first
    expect(slow).toHaveBeenCalledTimes(1)
  })

  it('gives a photo to one sender at a time, and back if that sender went quiet', async () => {
    // The app and the service worker share the store, not a flight: the lease
    // in the record is what decides which of them may send.
    const store = inMemory()
    setStore(store)
    await queuePhoto(7, photo(), 'en', 'leased')
    const now = Date.now()
    expect(await store.claim('leased', now)).toBe(true)
    expect(await store.claim('leased', now + 1000)).toBe(false)          // the other sender
    expect(await store.claim('leased', now + LEASE_MS + 1)).toBe(true)   // the first one died mid-send
    expect(await store.claim('missing', now)).toBe(false)
  })

  it('lets go of a photo too old to describe the field', async () => {
    const q = await queuePhoto(7, photo(), 'en', 'old')
    const store = inMemory()
    setStore(store)
    await store.put({ ...q, at: Date.now() - KEEP_MS - 1 })
    const send = vi.fn(async () => answer(7))
    await flush(send)
    expect(send).not.toHaveBeenCalled()
    expect(await pendingPhotos()).toEqual([])
  })

  it('tells the screen how many are waiting and when one was answered', async () => {
    const seen: OutboxChange[] = []
    const on = (e: Event) => seen.push((e as CustomEvent<OutboxChange>).detail)
    window.addEventListener(EVENT, on)
    try {
      await queuePhoto(7, photo(), 'en', 'x')
      await vi.waitFor(() => expect(seen.at(-1)?.pending).toBe(1))
      await flush(async () => answer(42))
      await vi.waitFor(() => expect(seen.some((c) => c.sent?.result.problem_id === 42 && c.pending === 0)).toBe(true))
    } finally {
      window.removeEventListener(EVENT, on)
    }
  })
})

describe('a slow link is not retried every minute', () => {
  // Each try on a crawling link uploads most of the photo before it gives up.
  // Every minute while the app was open, that was ~15 MB an hour of prepaid data.
  it('waits longer after each failed send, up to half an hour', () => {
    expect([0, 1, 2, 3, 4].map(backoffMs)).toEqual([0, BACKOFF_MS, 2 * BACKOFF_MS, 4 * BACKOFF_MS, 8 * BACKOFF_MS])
    expect(backoffMs(40)).toBe(BACKOFF_MAX_MS)
  })

  it('leaves a photo alone until its wait is over', async () => {
    await queuePhoto(7, photo(), 'en', 'slow')
    const failing = vi.fn(async () => { throw refused(503) })
    await flush(failing)
    await flush(failing)                      // a minute has not passed
    expect(failing).toHaveBeenCalledTimes(1)
    const [q] = await pendingPhotos()
    expect(q.tries).toBe(1)
    expect(q.lastTry).toBeGreaterThan(Date.now() - 5000)

    vi.useFakeTimers({ now: Date.now() + BACKOFF_MS + 1, toFake: ['Date'] })
    try {
      await flush(failing)
      expect(failing).toHaveBeenCalledTimes(2)
      await flush(failing)                    // now the wait is two minutes
      expect(failing).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('sends at once when the connection comes back, whatever the wait', async () => {
    await queuePhoto(7, photo(), 'en', 'back')
    await flush(async () => { throw offline() })
    const send = vi.fn(async (q: Queued) => answer(q.farmId))
    const stop = startOutbox(send)            // its first flush finds the photo still waiting
    try {
      await new Promise((r) => setTimeout(r, 0))
      expect(send).not.toHaveBeenCalled()
      window.dispatchEvent(new Event('online'))
      await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1))
    } finally {
      stop()
    }
  })

  it('holds the lease longer than the patient upload may take', async () => {
    const { PATIENT_UPLOAD_TIMEOUT_MS } = await import('../api/client')
    expect(LEASE_MS).toBeGreaterThan(PATIENT_UPLOAD_TIMEOUT_MS)
  })
})
