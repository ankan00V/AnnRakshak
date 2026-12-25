// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Photographs waiting for signal.
 *
 *  A farmer photographs a sick plant at the edge of the field, where the
 *  signal gives out. Before this the photo simply failed: the screen said it
 *  could not reach the server, and the picture — the one thing they walked out
 *  to get — was gone the moment they left the screen. Now it is kept on the
 *  phone and sent the moment there is a connection: when the app is next open
 *  and online, and, on phones whose browser supports it, by the service worker
 *  even with the app closed (public/sw.js reads this same store).
 *
 *  Kept for three days at most. A photo older than that describes a field that
 *  has moved on, and an answer about it would be about the wrong plant.
 *
 *  Each photo is sent once. The app and the service worker can both be
 *  running, so a photo is claimed with a short lease before it is sent; and it
 *  carries its own reference, so a send that reached the server but whose
 *  answer was lost is recognised there rather than diagnosed twice.
 */
import type { DiagnoseResult, Lang } from '../api/types'
import { markStale } from './hooks'

export const DB_NAME = 'annrakshak'
export const STORE = 'outbox'
export const SYNC_TAG = 'ar-outbox'
export const KEEP_MS = 3 * 24 * 3600 * 1000
/** Longer than an outbox send may take (PATIENT_UPLOAD_TIMEOUT_MS in
 *  api/client.ts, three minutes), so a slow send is not mistaken for a dead
 *  one and sent again by the other sender. public/sw.js keeps the same. */
export const LEASE_MS = 240_000
/** The wait after the first failed send; it doubles with each one after,
 *  up to BACKOFF_MAX_MS. */
export const BACKOFF_MS = 60_000
export const BACKOFF_MAX_MS = 30 * 60_000
export const EVENT = 'ar-outbox'

export type Queued = {
  id: string
  farmId: number
  lang: Lang
  blob: Blob
  at: number
  tries: number
  lease: number
  /** When the last send failed; with `tries`, when the next may go. Absent on
   *  a photo never tried, and on one kept by an older version of the app. */
  lastTry?: number
}

export type Sent = { id: string; farmId: number; result: DiagnoseResult }
export type OutboxChange = { pending: number; sent?: Sent; dropped?: Queued }

/** Where the queue lives. IndexedDB on a phone; memory where there is none
 *  (a test, or a browser that refuses storage in private mode) — then a photo
 *  survives as long as the tab, which is still better than not at all. */
export interface Store {
  all(): Promise<Queued[]>
  put(q: Queued): Promise<void>
  del(id: string): Promise<void>
  /** Take the lease on `id` if nobody holds it; false if someone does. */
  claim(id: string, now: number): Promise<boolean>
  /** Put a claimed photo back after a send that failed — unless it has gone
   *  meanwhile. A log-out clears the queue while a slow send is still on its
   *  way; writing the photo back when that send fails would leave one farmer's
   *  field on a shared phone after they had left it. */
  giveBack(q: Queued): Promise<void>
}

function memoryStore(): Store {
  const items = new Map<string, Queued>()
  return {
    all: async () => [...items.values()].sort((a, b) => a.at - b.at),
    put: async (q) => { items.set(q.id, { ...q }) },
    del: async (id) => { items.delete(id) },
    claim: async (id, now) => {
      const q = items.get(id)
      if (!q || q.lease > now) return false
      items.set(id, { ...q, lease: now + LEASE_MS })
      return true
    },
    giveBack: async (q) => { if (items.has(q.id)) items.set(q.id, { ...q }) },
  }
}

function idb<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

let connection: Promise<IDBDatabase> | null = null

/** One connection for the page, opened on first use and kept.
 *
 *  Opening one per read and write, with the 60-second poll on top, left a
 *  pile of open connections for the garbage collector on a phone with little
 *  memory — and an open connection is what blocks a later version of this
 *  database from upgrading. So the one connection steps aside the moment
 *  another tab or a new service worker asks to upgrade (versionchange), and
 *  the next use opens a fresh one. A failed open is not kept either. */
function open(): Promise<IDBDatabase> {
  if (!connection) {
    connection = new Promise<IDBDatabase>((resolve, reject) => {
      const r = indexedDB.open(DB_NAME, 1)
      r.onupgradeneeded = () => {
        if (!r.result.objectStoreNames.contains(STORE)) r.result.createObjectStore(STORE, { keyPath: 'id' })
      }
      r.onsuccess = () => {
        const db = r.result
        const forget = () => { if (connection === mine) connection = null }
        db.onversionchange = () => {
          db.close()
          forget()
        }
        db.onclose = forget   // closed by the browser (storage cleared, disk trouble)
        resolve(db)
      }
      r.onerror = () => reject(r.error)
      r.onblocked = () => reject(new Error('outbox database blocked'))
    })
    const mine = connection
    mine.catch(() => { if (connection === mine) connection = null })
  }
  return connection
}

/** Close the page's connection, for a test or a sign-out. */
export async function closeOutboxDb(): Promise<void> {
  const c = connection
  connection = null
  if (c) (await c.catch(() => null))?.close()
}

function indexedStore(): Store {
  const tx = async (mode: IDBTransactionMode) => {
    const used = open()
    const db = await used
    try {
      return db.transaction(STORE, mode).objectStore(STORE)
    } catch {
      // Closed under us between the open and this transaction: open again once.
      if (connection === used) connection = null
      return (await open()).transaction(STORE, mode).objectStore(STORE)
    }
  }
  return {
    all: async () => ((await idb((await tx('readonly')).getAll())) as Queued[]).sort((a, b) => a.at - b.at),
    put: async (q) => { await idb((await tx('readwrite')).put(q)) },
    del: async (id) => { await idb((await tx('readwrite')).delete(id)) },
    // Read and write in one transaction, so the app and the service worker
    // cannot both find the lease free.
    claim: async (id, now) => {
      const s = await tx('readwrite')
      const q = (await idb(s.get(id))) as Queued | undefined
      if (!q || q.lease > now) return false
      await idb(s.put({ ...q, lease: now + LEASE_MS }))
      return true
    },
    giveBack: async (q) => {
      const s = await tx('readwrite')
      if (await idb(s.get(q.id))) await idb(s.put(q))
    },
  }
}

let store: Store | null = null
function current(): Store {
  if (!store) store = typeof indexedDB !== 'undefined' ? indexedStore() : memoryStore()
  return store
}

/** For tests, and nothing else. */
export function setStore(s: Store | null) {
  store = s
}
export const inMemory = memoryStore

function announce(change: Omit<OutboxChange, 'pending'>) {
  // A photo sent (by this page or the service worker) is a new problem on the
  // farm: Home and History must ask again rather than show the list from before.
  if (change.sent) markStale()
  void pendingPhotos().then((p) => {
    window.dispatchEvent(new CustomEvent<OutboxChange>(EVENT, { detail: { pending: p.length, ...change } }))
  }).catch(() => undefined)
}

export function newId(): string {
  try {
    return crypto.randomUUID()
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  }
}

/** Keep a photograph to send when there is signal. */
export async function queuePhoto(farmId: number, blob: Blob, lang: Lang, id = newId()): Promise<Queued> {
  const q: Queued = { id, farmId, lang, blob, at: Date.now(), tries: 0, lease: 0 }
  try {
    await current().put(q)
  } catch {
    // Storage refused (full, or private mode): keep it for this tab at least.
    store = memoryStore()
    await store.put(q)
  }
  announce({})
  void askForSync()
  return q
}

export async function pendingPhotos(farmId?: number): Promise<Queued[]> {
  const now = Date.now()
  const all = (await current().all()).filter((q) => now - q.at < KEEP_MS)
  return farmId == null ? all : all.filter((q) => q.farmId === farmId)
}

/** Drop waiting photographs: all of them, or those `keep` says no to.
 *
 *  A photo waiting here is one farmer's field, kept on the phone itself. When
 *  that farmer logs out, or someone else signs in on the same phone, it must
 *  not stay behind for the next person — nor be sent under their account. */
export async function clearOutbox(keep: (q: Queued) => boolean = () => false): Promise<number> {
  const s = current()
  let dropped = 0
  for (const q of await s.all()) {
    if (keep(q)) continue
    await s.del(q.id)
    dropped += 1
  }
  if (dropped) announce({})
  return dropped
}

/** Drop the photographs that have waited longer than KEEP_MS. */
export async function dropExpired(): Promise<number> {
  const now = Date.now()
  return clearOutbox((q) => now - q.at < KEEP_MS)
}

export type Send = (q: Queued) => Promise<DiagnoseResult>

const statusOf = (e: unknown) => (e as { status?: number })?.status

/** Nobody is signed in: the session ran out while the phone had no signal.
 *  A session lasts a day and a photo is kept for three, so this is the
 *  ordinary end of a long time offline, and says nothing about the photo. */
const signedOut = (e: unknown) => statusOf(e) === 401

/** Why a send failed, which decides whether the photo is kept. */
export function keepAfter(e: unknown): boolean {
  const status = statusOf(e)
  // Waiting for its farmer to sign in again. If somebody else signs in
  // instead, their sign-in drops it (auth/AuthContext.tsx, leaveOnly).
  if (signedOut(e)) return true
  // No connection, a timeout, the server busy or failing: try again later.
  if (status == null || status === 0 || status === 408 || status === 429 || status >= 500) return true
  // Refused for good (the field was deleted, the photo cannot be read):
  // sending it again will not change the answer.
  return false
}

/** How long to leave a photo after its `tries`-th failed send.
 *
 *  A connected-but-crawling link is the hard case: each try uploads most of
 *  the photo, runs out of time and starts again. Retried every minute while
 *  the app was open, that was about 15 MB an hour of a farmer's prepaid data,
 *  for a photo that might never arrive. So the wait doubles — one minute, two,
 *  four — up to half an hour. A connection that comes back is not this case:
 *  startOutbox sends at once on 'online', whatever the wait says. */
export function backoffMs(tries: number): number {
  if (tries <= 0) return 0
  return Math.min(BACKOFF_MAX_MS, BACKOFF_MS * 2 ** (tries - 1))
}

/** Whether a photo's wait after its last failed send is over. */
export function due(q: Queued, now: number): boolean {
  return q.tries <= 0 || now >= (q.lastTry ?? 0) + backoffMs(q.tries)
}

let flushing: Promise<Sent[]> | null = null

/** Send what is waiting, oldest first. One flush at a time; stops at the first
 *  sign that there is still no connection, or nobody signed in, rather than
 *  failing every photo.
 *  `now`: the connection has just come back, so a photo still in its wait
 *  after earlier failures goes anyway. */
export function flush(send: Send, opts: { now?: boolean } = {}): Promise<Sent[]> {
  if (!flushing) {
    flushing = run(send, opts.now ?? false).finally(() => { flushing = null })
  }
  return flushing
}

async function run(send: Send, ignoreWait: boolean): Promise<Sent[]> {
  const s = current()
  const sent: Sent[] = []
  const now = Date.now()
  for (const q of await s.all()) {
    if (now - q.at >= KEEP_MS) {
      await s.del(q.id)
      announce({ dropped: q })
      continue
    }
    if (!ignoreWait && !due(q, now)) continue
    if (!(await s.claim(q.id, Date.now()))) continue
    try {
      const result = await send(q)
      await s.del(q.id)
      const done = { id: q.id, farmId: q.farmId, result }
      sent.push(done)
      announce({ sent: done })
    } catch (e) {
      if (signedOut(e)) {
        // Put back exactly as it was. The link was not at fault, so this is
        // not a try to wait longer after: the photo goes the moment its
        // farmer is signed in, when the app starts the outbox again.
        await s.giveBack({ ...q, lease: 0 })
        break
      }
      if (keepAfter(e)) {
        await s.giveBack({ ...q, tries: q.tries + 1, lease: 0, lastTry: Date.now() })
        if (statusOf(e) === 0) break   // still offline: the rest would fail too
      } else {
        await s.del(q.id)
        announce({ dropped: q })
      }
    }
  }
  return sent
}

/** Ask the browser to wake the service worker when the connection is back,
 *  so the photo goes even if the app is closed. Not every browser can. */
export async function askForSync(): Promise<boolean> {
  try {
    const reg = await navigator.serviceWorker?.getRegistration('/')
    const sync = (reg as unknown as { sync?: { register(tag: string): Promise<void> } } | undefined)?.sync
    if (!sync) return false
    await sync.register(SYNC_TAG)
    return true
  } catch {
    return false
  }
}

/** Flush now, and again whenever the connection or the app comes back. */
export function startOutbox(send: Send): () => void {
  const go = () => {
    if (navigator.onLine !== false) void flush(send).catch(() => undefined)
  }
  // Back online: the waits were for a link that was failing, and this is a new one.
  const online = () => void flush(send, { now: true }).catch(() => undefined)
  const back = () => { if (document.visibilityState === 'visible') go() }
  // The service worker sends from the background; tell this tab when it has.
  const fromWorker = (ev: MessageEvent) => {
    if (ev.data?.type === 'outbox-sent') announce({ sent: ev.data.sent as Sent })
  }
  window.addEventListener('online', online)
  document.addEventListener('visibilitychange', back)
  navigator.serviceWorker?.addEventListener?.('message', fromWorker)
  const timer = window.setInterval(go, 60_000)
  go()
  return () => {
    window.removeEventListener('online', online)
    document.removeEventListener('visibilitychange', back)
    navigator.serviceWorker?.removeEventListener?.('message', fromWorker)
    window.clearInterval(timer)
  }
}
