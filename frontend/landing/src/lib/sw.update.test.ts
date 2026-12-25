// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import code from '../../public/sw.js?raw'

/** The caches of one origin, as far as sw.js uses them. */
function fakeCaches(start: Record<string, string[]>) {
  const key = (r: string | { url: string }) => new URL(typeof r === 'string' ? r : r.url, 'https://annrakshak.test').pathname
  const open = (paths: string[]) => {
    const kept = new Map(paths.map((p) => [p, `body of ${p}`]))
    return {
      kept,
      keys: async () => [...kept.keys()].map((p) => ({ url: `https://annrakshak.test${p}` })),
      match: async (r: string | { url: string }) => kept.get(key(r)),
      put: async (r: string | { url: string }, body: string) => { kept.set(key(r), body) },
    }
  }
  const all = new Map(Object.entries(start).map(([n, paths]) => [n, open(paths)]))
  return {
    all,
    keys: async () => [...all.keys()],
    open: async (n: string) => { if (!all.has(n)) all.set(n, open([])); return all.get(n)! },
    delete: async (n: string) => all.delete(n),
    match: async () => undefined,
  }
}

async function activate(caches: ReturnType<typeof fakeCaches>) {
  const handlers: Record<string, (e: unknown) => void> = {}
  const self = {
    addEventListener: (type: string, fn: (e: unknown) => void) => { handlers[type] = fn },
    clients: { matchAll: async () => [], claim: async () => undefined },
    registration: {}, location: { origin: 'https://annrakshak.test' }, skipWaiting: async () => undefined,
  }
  new Function('self', 'caches', 'indexedDB', 'fetch', code)(self, caches, {}, vi.fn())
  let done: Promise<unknown> = Promise.resolve()
  handlers.activate({ waitUntil: (p: Promise<unknown>) => { done = p } })
  await done
}

describe('an update of the app', () => {
  it("keeps the farmer's language and its letters for the next field with no signal", async () => {
    const caches = fakeCaches({
      'annrakshak-old': ['/assets/mr-old1.js', '/assets/mr-new2.js', '/assets/index-abc.js', '/fonts/devanagari.woff2'],
      'somebody-elses': ['/x'],
    })
    await activate(caches)
    expect(caches.all.has('annrakshak-old')).toBe(false)
    expect(caches.all.has('somebody-elses')).toBe(true)
    const kept = [...caches.all.entries()].filter(([n]) => n.startsWith('annrakshak-')).flatMap(([, c]) => [...c.kept.keys()])
    // The newest table alone, the font, and none of the old app's own files.
    expect(kept.sort()).toEqual(['/assets/mr-new2.js', '/fonts/devanagari.woff2'])
  })
})
