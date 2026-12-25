// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { closeOutboxDb, flush, pendingPhotos, queuePhoto, setStore } from './outbox'

// The outbox on IndexedDB itself, not the in-memory store: one connection for
// the page, however many reads and writes, and out of the way the moment a
// newer version of the database asks to upgrade.

type Req = { result?: unknown; error?: unknown; onsuccess?: () => void; onerror?: () => void;
  onupgradeneeded?: () => void; onblocked?: () => void }

/** Just enough IndexedDB for the outbox: one store keyed on `id`. */
function fakeIndexedDB() {
  const rows = new Map<string, unknown>()
  const dbs: { closed: boolean; onversionchange?: () => void; onclose?: () => void }[] = []
  const later = (req: Req, value: unknown) => {
    queueMicrotask(() => { req.result = value; req.onsuccess?.() })
    return req
  }
  const store = () => ({
    getAll: () => later({}, [...rows.values()]),
    get: (id: string) => later({}, rows.get(id)),
    put: (v: { id: string }) => { rows.set(v.id, structuredClone(v)); return later({}, v.id) },
    delete: (id: string) => { rows.delete(id); return later({}, undefined) },
  })
  const factory = {
    opens: 0,
    dbs,
    open: () => {
      factory.opens += 1
      const db = {
        closed: false,
        objectStoreNames: { contains: () => true },
        transaction: () => {
          if (db.closed) throw new DOMException('closed', 'InvalidStateError')
          return { objectStore: store }
        },
        close: () => { db.closed = true },
      } as unknown as (typeof dbs)[number]
      dbs.push(db)
      return later({}, db)
    },
  }
  return factory
}

let idb: ReturnType<typeof fakeIndexedDB>
beforeEach(() => {
  idb = fakeIndexedDB()
  vi.stubGlobal('indexedDB', idb)
  setStore(null)          // pick the IndexedDB store, now that there is one
})
afterEach(async () => {
  await closeOutboxDb()
  setStore(null)
  vi.unstubAllGlobals()
})

describe('the outbox database connection', () => {
  it('is opened once for every read and write the page makes', async () => {
    await queuePhoto(7, new Blob(['a']), 'mr', 'p1')
    await queuePhoto(7, new Blob(['b']), 'mr', 'p2')
    await pendingPhotos(7)
    await flush(async (q) => ({ problem_id: q.farmId }) as never)
    expect(await pendingPhotos()).toEqual([])
    expect(idb.opens).toBe(1)
  })

  it('closes when a newer version asks to upgrade, and opens a fresh one after', async () => {
    await queuePhoto(7, new Blob(['a']), 'mr', 'p1')
    const first = idb.dbs[0]
    first.onversionchange?.()
    expect(first.closed).toBe(true)
    expect((await pendingPhotos()).map((q) => q.id)).toEqual(['p1'])
    expect(idb.opens).toBe(2)
  })

  it('opens again when the browser closed the connection under it', async () => {
    await pendingPhotos()
    idb.dbs[0].closed = true   // closed without telling anyone
    expect(await pendingPhotos()).toEqual([])
    expect(idb.opens).toBe(2)
  })
})
