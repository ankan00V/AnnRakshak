// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { FRAME_TAG, encodeFrame, packFrame, resetEncoder, unpackFrame } from './frameEncoder'
import { encode } from './frameWorker'

// A live-walk frame is cut on the phone, encoded off the page's thread where
// the browser allows it, and sent as bytes behind a small header that
// backend/app/routers/live.py reads back (test_live.py holds that end).

const JPEG = new Uint8Array([0xff, 0xd8, 0x01, 0x02, 0xff, 0xd9])

function video(w = 640, h = 480) {
  const v = document.createElement('video')
  Object.defineProperty(v, 'videoWidth', { value: w })
  Object.defineProperty(v, 'videoHeight', { value: h })
  return v
}

function canvas() {
  const c = document.createElement('canvas')
  const drawn: number[][] = []
  Object.defineProperty(c, 'getContext', { value: () => ({ drawImage: (...args: [unknown, number, number, number, number]) => drawn.push([args[3], args[4]]) }) })
  Object.defineProperty(c, 'toBlob', { value: (done: (b: Blob) => void) => done(new Blob([JPEG])) })
  return { c, drawn }
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetEncoder()
})

describe('the frame on the wire', () => {
  it('carries its number, where in a video it is from, and the JPEG', () => {
    const buf = packFrame(7, 12.3, JPEG.buffer)
    expect(new Uint8Array(buf)[0]).toBe(FRAME_TAG)
    const back = unpackFrame(buf)!
    expect(back.seq).toBe(7)
    expect(back.at).toBe(12.3)                      // exactly: it is shown as "seen at 0:12"
    expect([...back.jpeg]).toEqual([...JPEG])
  })

  it('says when a camera frame has no place in a video', () => {
    expect(unpackFrame(packFrame(1, null, JPEG.buffer))!.at).toBeNull()
  })

  it('is not mistaken for something else, or read from too few bytes', () => {
    const other = new Uint8Array(packFrame(1, null, JPEG.buffer))
    other[0] = 0x07
    expect(unpackFrame(other.buffer)).toBeNull()
    expect(unpackFrame(new ArrayBuffer(13))).toBeNull()
  })
})

describe('encoding a frame', () => {
  it('scales it down to the side asked for, on the canvas where there is no worker', async () => {
    const { c, drawn } = canvas()
    const out = await encodeFrame(video(1280, 720), 512, 0.72, c)
    expect(new Uint8Array(out!)).toEqual(JPEG)
    expect(drawn).toEqual([[512, 288]])
  })

  it('hands the frame to the worker when the browser has one, and keeps the page thread out of it', async () => {
    const posted: { id: number; quality: number; bitmap: { width: number; height: number } }[] = []
    class FakeWorker {
      onmessage: ((e: MessageEvent) => void) | null = null
      onerror: (() => void) | null = null
      postMessage(m: { id: number; quality: number; bitmap: { width: number; height: number } }) {
        posted.push(m)
        queueMicrotask(() => this.onmessage?.({ data: { id: m.id, jpeg: JPEG.buffer.slice(0) } } as MessageEvent))
      }
      terminate() {}
    }
    vi.stubGlobal('Worker', FakeWorker)
    vi.stubGlobal('OffscreenCanvas', class {})
    vi.stubGlobal('createImageBitmap', async (_v: unknown, o: { resizeWidth: number; resizeHeight: number }) =>
      ({ width: o.resizeWidth, height: o.resizeHeight, close() {} }))
    const { c, drawn } = canvas()
    const out = await encodeFrame(video(640, 480), 384, 0.6, c)
    expect(new Uint8Array(out!)).toEqual(JPEG)
    expect(posted).toHaveLength(1)
    expect(posted[0].bitmap).toMatchObject({ width: 384, height: 288 })
    expect(posted[0].quality).toBe(0.6)
    expect(drawn).toEqual([])                       // nothing drawn on the page's canvas
  })

  it('falls back to the canvas when the worker cannot start, and stops trying it', async () => {
    let made = 0
    class BrokenWorker {
      onmessage: ((e: MessageEvent) => void) | null = null
      onerror: (() => void) | null = null
      constructor() { made += 1 }
      postMessage() { queueMicrotask(() => this.onerror?.()) }
      terminate() {}
    }
    vi.stubGlobal('Worker', BrokenWorker)
    vi.stubGlobal('OffscreenCanvas', class {})
    vi.stubGlobal('createImageBitmap', async () => ({ width: 1, height: 1, close() {} }))
    const { c } = canvas()
    expect(new Uint8Array((await encodeFrame(video(), 512, 0.72, c))!)).toEqual(JPEG)
    expect(new Uint8Array((await encodeFrame(video(), 512, 0.72, c))!)).toEqual(JPEG)
    expect(made).toBe(1)
  })

  it('sends nothing for a preview that has no picture yet', async () => {
    expect(await encodeFrame(video(0, 0), 512, 0.72, canvas().c)).toBeNull()
  })
})

describe('the worker', () => {
  it('encodes the frame it is given and lets go of it', async () => {
    const closed: number[] = []
    vi.stubGlobal('OffscreenCanvas', class {
      getContext() { return { drawImage() {} } }
      async convertToBlob(o: { type: string; quality: number }) {
        expect(o).toEqual({ type: 'image/jpeg', quality: 0.72 })
        return new Blob([JPEG])
      }
    })
    const bitmap = { width: 10, height: 8, close: () => closed.push(1) } as unknown as ImageBitmap
    const reply = await encode({ id: 3, bitmap, quality: 0.72 })
    expect(reply.id).toBe(3)
    expect(new Uint8Array(reply.jpeg!)).toEqual(JPEG)
    expect(closed).toEqual([1])
  })

  it('answers null rather than nothing when the encoding fails', async () => {
    vi.stubGlobal('OffscreenCanvas', class {
      getContext() { return { drawImage() {} } }
      async convertToBlob(): Promise<Blob> { throw new Error('no encoder') }
    })
    const bitmap = { width: 1, height: 1, close() {} } as unknown as ImageBitmap
    expect(await encode({ id: 4, bitmap, quality: 0.6 })).toEqual({ id: 4, jpeg: null })
  })
})
