// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import code from '../../public/sw.js?raw'

/** The service worker's push handler, run against a fake worker scope.
 *
 *  It used to stay quiet whenever any app window was visible — so a warning
 *  for the farmer's other field, which that window was not showing, reached
 *  neither a toast nor the phone. It is quiet now only for the fields a
 *  visible window says it is hearing on its live stream. */
function worker() {
  const handlers: Record<string, (e: unknown) => void> = {}
  const shown: string[] = []
  const wins = [{ id: 'w1', visibilityState: 'visible' }]
  const self = {
    addEventListener: (type: string, fn: (e: unknown) => void) => { handlers[type] = fn },
    clients: { matchAll: async () => wins, claim: async () => undefined },
    registration: { showNotification: async (title: string) => { shown.push(title) } },
    location: { origin: 'https://annrakshak.test' },
    skipWaiting: async () => undefined,
  }
  new Function('self', 'caches', code)(self, {})
  const push = async (data: object) => {
    let done: Promise<unknown> = Promise.resolve()
    handlers.push({ data: { json: () => data }, waitUntil: (p: Promise<unknown>) => { done = p } })
    await done
  }
  const tell = (farms: number[]) =>
    handlers.message({ data: { type: 'streaming', farms }, source: { id: 'w1' }, waitUntil: () => undefined })
  return { push, tell, shown }
}

describe('push while the app is open', () => {
  it('is quiet for a field the open window is streaming, and shown for any other', async () => {
    const w = worker()
    w.tell([1])
    await w.push({ title: 'storm on field 1', farm: 1 })
    await w.push({ title: 'storm on field 2', farm: 2 })
    expect(w.shown).toEqual(['storm on field 2'])
  })

  it('is shown when the window lost its stream', async () => {
    const w = worker()
    w.tell([1])
    w.tell([])
    await w.push({ title: 'storm', farm: 1 })
    expect(w.shown).toEqual(['storm'])
  })
})
