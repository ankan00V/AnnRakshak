// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { photoEdge } from './image'

// Every retry of a photo comes out of a farmer's prepaid data, so the photo is
// sent no bigger than the people who read it need, and smaller on 2G.
const withConnection = (c: object | undefined) => Object.defineProperty(navigator, 'connection', {
  value: c, configurable: true,
})

afterEach(() => withConnection(undefined))

describe('how big a photo is sent', () => {
  it('is 1024 px on an ordinary link, or where the browser cannot tell', () => {
    withConnection(undefined)
    expect(photoEdge()).toBe(1024)
    withConnection({ effectiveType: '4g' })
    expect(photoEdge()).toBe(1024)
  })

  it('is 768 px on 2G or with Data Saver on', () => {
    for (const c of [{ effectiveType: '2g' }, { effectiveType: 'slow-2g' }, { effectiveType: '4g', saveData: true }]) {
      withConnection(c)
      expect(photoEdge()).toBe(768)
    }
  })
})
