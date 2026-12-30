// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import code from '../../public/sw.js?raw'
import { DB_NAME, KEEP_MS, LEASE_MS, STORE, SYNC_TAG, type Queued } from './outbox'

/** The service worker's half of the outbox: the photo sent with the app
 *  closed. It is run against a small IndexedDB of its own, holding records in
 *  the shape src/lib/outbox.ts writes, so the two halves cannot drift apart on
 *  what a refusal means. */

type Req = { result?: unknown; error?: unknown; onsuccess?: () => void; onerror?: () => void }

/** One object store of one database: what sw.js uses of IndexedDB, no more. */
function fakeIndexedDb(rows: Map<string, Queued>) {
  const answer = (result: unknown) => {
    const req: Req = { result }
    queueMicrotask(() => req.onsuccess?.())
    return req
  }
  const store = {
    getAll: () => answer([...rows.values()].map((q) => ({ ...q }))),
    get: (id: string) => answer(rows.has(id) ? { ...rows.get(id)! } : undefined),
    put: (q: Queued) => { rows.set(q.id, { ...q }); return answer(q.id) },
    delete: (id: string) => { rows.delete(id); return answer(undefined) },
  }
  const db = {
    objectStoreNames: { contains: (name: string) => name === STORE },
    transaction: (name: string) => ({ objectStore: () => { expect(name).toBe(STORE); return store } }),
    close: () => undefined,
  }
  return { open: (name: string) => { expect(name).toBe(DB_NAME); return answer(db) } }
}

function worker(queued: Queued[], respond: (url: string) => Promise<Response>) {
  const rows = new Map(queued.map((q) => [q.id, q]))
  const handlers: Record<string, (e: unknown) => void> = {}
  const self = {
    addEventListener: (type: string, fn: (e: unknown) => void) => { handlers[type] = fn },
    clients: { matchAll: async () => [], claim: async () => undefined },
    registration: { showNotification: async () => undefined },
    location: { origin: 'https://annrakshak.test' },
    skipWaiting: async () => undefined,
  }
  const fetched = vi.fn(respond)
  new Function('self', 'caches', 'indexedDB', 'fetch', code)(self, {}, fakeIndexedDb(rows), fetched)
  /** The browser waking the worker because the connection is back. */
  const sync = () => {
    let done: Promise<unknown> = Promise.resolve()
    handlers.sync({ tag: SYNC_TAG, waitUntil: (p: Promise<unknown>) => { done = p } })
    return done
  }
  return { rows, fetched, sync }
}

const queued = (id: string, over: Partial<Queued> = {}): Queued => ({
  id, farmId: 7, lang: 'mr', blob: new Blob(['jpeg'], { type: 'image/jpeg' }), at: Date.now(), tries: 0, lease: 0, ...over,
})
const refuse = (status: number) => async () => new Response('{}', { status })

describe('a photo sent with the app closed', () => {
  it('goes, and is not kept once it has gone', async () => {
    const w = worker([queued('a')], refuse(200))
    await w.sync()
    expect(w.fetched.mock.calls.map(([url]) => url)).toEqual(['/api/farms/7/diagnose'])
    expect(w.rows.size).toBe(0)
  })

  it('waits for the next sign-in when the session has run out', async () => {
    const w = worker([queued('a', { at: Date.now() - 2 }), queued('b')], refuse(401))
    await w.sync()                                   // settles: a retried sync cannot sign anybody in
    expect(w.fetched).toHaveBeenCalledTimes(1)       // the second would be answered the same
    // Free for the app to send at once: no lease held, no failed link counted.
    expect([...w.rows.values()].map((q) => [q.id, q.tries, q.lease, q.lastTry]))
      .toEqual([['a', 0, 0, undefined], ['b', 0, 0, undefined]])
  })

  it('does not come back after a log-out cleared it mid-send', async () => {
    const w = worker([queued('a')], async () => { w.rows.clear(); return new Response('{}', { status: 401 }) })
    await w.sync()
    expect(w.rows.size).toBe(0)
  })

  it('is tried again later when the server is only busy', async () => {
    const w = worker([queued('a')], refuse(503))
    await expect(w.sync()).rejects.toThrow('server 503')
    expect(w.rows.get('a')).toMatchObject({ tries: 1, lease: 0 })
  })

  it('is dropped when the server refuses it for good, or it is too old', async () => {
    const gone = worker([queued('a')], refuse(404))
    await gone.sync()
    expect(gone.rows.size).toBe(0)

    const old = worker([queued('a', { at: Date.now() - KEEP_MS - 1 })], refuse(200))
    await old.sync()
    expect(old.fetched).not.toHaveBeenCalled()
    expect(old.rows.size).toBe(0)
  })

  it('is left to the app while the app is sending it', async () => {
    const w = worker([queued('a', { lease: Date.now() + LEASE_MS })], refuse(200))
    await w.sync()
    expect(w.fetched).not.toHaveBeenCalled()
    expect(w.rows.size).toBe(1)
  })
})
