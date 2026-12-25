// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { streamTeller } from './streaming'

/** A page's service worker container: no controller until a worker takes
 *  control, which it announces with 'controllerchange'. */
function container() {
  const told: number[][] = []
  const listeners = new Set<() => void>()
  const sw = {
    controller: null as null | { postMessage: (m: { farms: number[] }) => void },
    addEventListener: (_: string, fn: () => void) => { listeners.add(fn) },
    removeEventListener: (_: string, fn: () => void) => { listeners.delete(fn) },
  }
  const control = () => {
    sw.controller = { postMessage: (m) => { told.push(m.farms) } }
    listeners.forEach((fn) => fn())
  }
  return { sw: sw as unknown as ServiceWorkerContainer, told, control, listeners }
}

describe('telling the service worker what the open window hears', () => {
  it('names every field the stream covers as it opens, not one at a time as events arrive', () => {
    const c = container()
    c.control()
    const t = streamTeller(c.sw, 1)
    t.up()
    t.covers([1, 2, 3])
    expect(c.told.at(-1)).toEqual([1, 2, 3])
    t.heard(2)
    expect(c.told).toHaveLength(2)  // nothing new to say
  })

  it('tells a worker that takes control after the stream opened', () => {
    const c = container()
    const t = streamTeller(c.sw, 1)
    t.up()
    t.covers([1, 2])
    expect(c.told).toEqual([])  // a first load: nobody to tell yet
    c.control()
    expect(c.told).toEqual([[1, 2]])
  })

  it('says nothing is heard while the stream is down, and stops listening once closed', () => {
    const c = container()
    c.control()
    const t = streamTeller(c.sw, 1)
    t.up()
    t.covers([1, 2])
    t.down()
    expect(c.told.at(-1)).toEqual([])
    t.up()
    expect(c.told.at(-1)).toEqual([1, 2])
    t.close()
    expect(c.told.at(-1)).toEqual([])
    expect(c.listeners.size).toBe(0)
  })
})
