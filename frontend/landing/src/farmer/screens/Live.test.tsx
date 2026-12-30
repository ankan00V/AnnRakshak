// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Farm, Home } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import { CONNECT_TIMEOUT_MS, unpackFrame } from '../../lib/frameEncoder'
import Live from './Live'

// The phone half of the flagship: a camera walk over a socket that drops,
// comes back, and must never let one connection's trouble land on another.
// The socket is a fake the test drives message by message; everything else on
// the screen is the real thing.

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      farms: async () => [{ id: 7, read_only: false }] as Farm[],
      home: async () => ({ farm: { id: 7, photo_diagnosis: true }, problems: [] }) as unknown as Home,
      // No voice in a test: the speaker falls back to silence.
      tts: async () => { throw new Error('no voice here') },
    },
  }
})

type Msg = Record<string, unknown>

class FakeSocket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3
  static all: FakeSocket[] = []
  readyState = 0
  sent: Msg[] = []
  onopen: (() => void) | null = null
  onmessage: ((e: MessageEvent) => void) | null = null
  onclose: (() => void) | null = null
  url: string
  constructor(url: string) {
    this.url = url
    FakeSocket.all.push(this)
  }
  /** Frames go as bytes; everything else as JSON. Both are kept as messages. */
  binary = 0
  send(d: string | ArrayBuffer) {
    if (typeof d === 'string') return void this.sent.push(JSON.parse(d))
    const f = unpackFrame(d)
    if (!f) throw new Error('bytes that are not a frame')
    this.binary += 1
    this.sent.push({ type: 'frame', seq: f.seq, at: f.at, bytes: f.jpeg.byteLength })
  }
  /** What the page asks for. A real browser reports the close later, on its
   *  own; the test decides when that happens, with `drop`. */
  close() { this.readyState = 3 }
  open() { act(() => { this.readyState = 1; this.onopen?.() }) }
  receive(m: Msg) { act(() => { this.onmessage?.({ data: JSON.stringify(m) } as MessageEvent) }) }
  /** The line goes, or a close the page asked for earlier is finally reported. */
  drop() { act(() => { this.readyState = 3; this.onclose?.() }) }
  frames() { return this.sent.filter((m) => m.type === 'frame').length }
}

const CONTEXT = {
  location: { lat: 21.17, lon: 79.65, source: 'farm', accuracy_m: null, km_from_farm: 0, far_from_farm: false },
  weather_now: { temp_c: 28, rh_pct: 70 }, forecast: null, soil: { ph: null, moisture: null },
  crop: { id: 'rice', name: 'Rice', stage: 'tillering', stage_name: 'Tillering', das: 40, photo_model: true },
  risks: [],
}
const ready = (token: string, resumed = false): Msg => ({
  type: 'ready', context: CONTEXT, photo_model: true, resume: token, resumed,
  guide: { step: 'leaf_top', kind: 'close', index: 2, total: 6, need: 4, got: 1, text: 'Show the top of a leaf.' },
})

const restore: (() => void)[] = []
let cameraEnded: () => void = () => undefined
function stub(target: object, key: string, desc: PropertyDescriptor) {
  const before = Object.getOwnPropertyDescriptor(target, key)
  Object.defineProperty(target, key, { configurable: true, ...desc })
  restore.push(() => (before ? Object.defineProperty(target, key, before) : delete (target as Record<string, unknown>)[key]))
}

beforeEach(() => {
  FakeSocket.all = []
  clearCache()
  localStorage.setItem('ar.farm', '7')
  vi.stubGlobal('WebSocket', FakeSocket)
  // A phone: a coarse pointer and a camera.
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: q === '(pointer: coarse)', media: q, addEventListener() {}, removeEventListener() {},
  }))
  const track = {
    stop() {}, getCapabilities: () => ({}),
    addEventListener(name: string, fn: () => void) { if (name === 'ended') cameraEnded = fn },
  }
  const stream = { getTracks: () => [track], getVideoTracks: () => [track] }
  stub(navigator, 'mediaDevices', { value: { getUserMedia: async () => stream } })
  stub(navigator, 'geolocation', { value: undefined })
  // A camera preview with a picture in it, and a canvas that can cut a frame.
  stub(HTMLMediaElement.prototype, 'readyState', { get: () => 4 })
  stub(HTMLMediaElement.prototype, 'play', { value: async () => undefined })
  stub(HTMLMediaElement.prototype, 'srcObject', { get: () => null, set() {} })
  stub(HTMLVideoElement.prototype, 'videoWidth', { get: () => 640 })
  stub(HTMLVideoElement.prototype, 'videoHeight', { get: () => 480 })
  stub(HTMLCanvasElement.prototype, 'getContext', { value: () => ({ drawImage() {} }) })
  stub(HTMLCanvasElement.prototype, 'toBlob', {
    value: (done: (b: Blob | null) => void) => done(new Blob([new Uint8Array([0xff, 0xd8, 0xff, 0xd9])], { type: 'image/jpeg' })),
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  while (restore.length) restore.pop()!()
})

async function startCall(): Promise<FakeSocket> {
  render(<MemoryRouter><FarmerProvider><Live /></FarmerProvider></MemoryRouter>)
  const before = FakeSocket.all.length
  await userEvent.click(await screen.findByRole('button', { name: /start live check/i }))
  await waitFor(() => expect(FakeSocket.all.length).toBe(before + 1))
  const ws = FakeSocket.all.at(-1)!
  ws.open()
  expect(ws.sent[0]).toMatchObject({ type: 'start', mode: 'walk' })
  return ws
}

const pause = (ms: number) => act(() => new Promise((r) => setTimeout(r, ms)))

describe('the live call on a phone', () => {
  it('sends frames while the farmer is walking', async () => {
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.frames()).toBeGreaterThan(0))
  })

  it('does not let a connection it has given up on end the next call', async () => {
    // A "call dropped" screen used to leave its socket open, and the server
    // only lets an idle one go ninety seconds later. When that close finally
    // arrived it landed on whatever call the farmer had started since, and
    // set that one redialling over the top of their walk.
    const first = await startCall()
    first.receive(ready('t1'))
    first.receive({ type: 'error', code: 'RESUME_UNKNOWN' })   // the walk is gone
    expect(await screen.findByText(/call with the AI dropped/i)).toBeInTheDocument()
    expect(first.readyState).toBe(3)   // and the line it was on is hung up

    await userEvent.click(screen.getByRole('button', { name: /start live check/i }))
    await waitFor(() => expect(FakeSocket.all.length).toBe(2))
    const second = FakeSocket.all[1]
    second.open()
    second.receive(ready('t2'))

    first.drop()                       // the old line's close, arriving late
    await pause(1200)                  // longer than the first redial wait
    expect(screen.queryByText(/line dropped/i)).not.toBeInTheDocument()
    expect(FakeSocket.all.length).toBe(2)
    expect(second.frames()).toBeGreaterThan(0)
  })

  it('sends the phone\'s position again when the line dropped before the server took it', async () => {
    // The fix was written to the line, which then dropped. The walk came back
    // on the field's position, and the fix was never sent again: the walk was
    // saved without GPS and without the far-from-field warning.
    stub(navigator, 'geolocation', { value: {
      getCurrentPosition: (ok: PositionCallback) => ok({ coords: { latitude: 21.2, longitude: 79.7, accuracy: 12 } } as GeolocationPosition),
    } })
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.sent.some((m) => m.type === 'where')).toBe(true))
    ws.drop()                                  // before the server answered with its context

    await waitFor(() => expect(FakeSocket.all.length).toBe(2), { timeout: 2000 })
    const back = FakeSocket.all[1]
    back.open()
    back.receive(ready('t2', true))            // still on the field's position
    expect(back.sent.filter((m) => m.type === 'where')).toEqual([{ type: 'where', lat: 21.2, lon: 79.7, accuracy: 12 }])
  })

  it('does not send the position again when the walk came back with it', async () => {
    stub(navigator, 'geolocation', { value: {
      getCurrentPosition: (ok: PositionCallback) => ok({ coords: { latitude: 21.2, longitude: 79.7, accuracy: 12 } } as GeolocationPosition),
    } })
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.sent.some((m) => m.type === 'where')).toBe(true))
    ws.drop()

    await waitFor(() => expect(FakeSocket.all.length).toBe(2), { timeout: 2000 })
    const back = FakeSocket.all[1]
    back.open()
    const gps = { ...CONTEXT, location: { ...CONTEXT.location, lat: 21.2, lon: 79.7, source: 'gps', accuracy_m: 12 } }
    back.receive({ ...ready('t2', true), context: gps })
    expect(back.sent.some((m) => m.type === 'where')).toBe(false)
  })

  it('keeps the question on screen when the line drops while it is being read', async () => {
    // Every view is in, and the look-alike question is up. The line drops and
    // comes back. Sending frames again made the server announce the walk done
    // a second time — and that second "done" finished the call underneath the
    // question, throwing the farmer's answer away.
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.frames()).toBeGreaterThan(0))
    ws.receive({
      type: 'ask', cue_id: 'cue1', question: 'Are the spots shaped like an eye?',
      candidates: [{ id: 'a', name: 'Blast', signature: 'eye-shaped' }, { id: 'b', name: 'Brown spot', signature: 'round' }],
    })
    ws.receive({ type: 'steps_done', asked: true })
    ws.drop()

    expect(await screen.findByText(/line dropped/i)).toBeInTheDocument()
    await waitFor(() => expect(FakeSocket.all.length).toBe(2), { timeout: 2000 })
    const back = FakeSocket.all[1]
    back.open()
    expect(back.sent[0]).toEqual({ type: 'resume', token: 't1' })
    back.receive(ready('t2', true))

    await pause(800)
    expect(back.frames()).toBe(0)
    expect(back.sent.some((m) => m.type === 'finish')).toBe(false)
    expect(screen.getByText('Are the spots shaped like an eye?')).toBeInTheDocument()

    // And the answer, when it comes, is the one that finishes the walk.
    await userEvent.click(screen.getByRole('button', { name: /^yes$/i }))
    expect(back.sent.filter((m) => m.type !== 'ping').slice(-2)).toEqual([
      { type: 'answer', cue_id: 'cue1', answer: 'yes' },
      { type: 'finish', send_to_expert: false },
    ])
  })

  it('ends the call when another app takes the camera, instead of redialling into a black screen', async () => {
    // An incoming phone call takes the camera. The line was closed as part of
    // stopping, the close was read as a dropped line, and the call redialled
    // back into "live" with no picture and a voice still giving directions.
    const ws = await startCall()
    ws.receive(ready('t1'))
    act(() => cameraEnded())
    expect(await screen.findByText(/another app is using the camera/i)).toBeInTheDocument()
    ws.drop()                          // the close it asked for, reported
    await pause(1200)
    expect(FakeSocket.all.length).toBe(1)
    expect(screen.queryByText(/line dropped/i)).not.toBeInTheDocument()
    expect(screen.getByText(/another app is using the camera/i)).toBeInTheDocument()
  })

  it('does not send the next frame on a late reply to an earlier one', async () => {
    // Only the reply to the frame in flight frees the next one. A late reply
    // used to, so two frames rode at once on exactly the links that were
    // struggling, and the link was never timed again.
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.frames()).toBe(1))
    const reply = (seq: number) => ({
      type: 'frame', seq, quality: { ok: true, hint: null, hint_text: null, sharp: 50, bright: 120, veg: 0.6 },
      counted: true, advanced: false, live: null,
      guide: { step: 'leaf_top', kind: 'close', index: 2, total: 6, need: 4, got: 2, text: 'Show the top of a leaf.' },
    })
    ws.receive(reply(0))               // an answer to something older
    await pause(900)
    expect(ws.frames()).toBe(1)
    ws.receive(reply(1))               // the answer to the frame in flight
    await waitFor(() => expect(ws.frames()).toBe(2))
  })

  it('sends each frame as the JPEG itself, not as base64 inside JSON', async () => {
    const ws = await startCall()
    ws.receive(ready('t1'))
    await waitFor(() => expect(ws.frames()).toBe(1))
    expect(ws.binary).toBe(1)
    expect(ws.sent.find((m) => m.type === 'frame')).toEqual({ type: 'frame', seq: 1, at: null, bytes: 4 })
  })

  it('dials straight away and sends the GPS fix when it comes', async () => {
    // A high-accuracy fix can take seconds in a field. The call used to wait
    // up to six of them, camera up and nothing said, before it even dialled.
    let fix: (p: GeolocationPosition) => void = () => undefined
    stub(navigator, 'geolocation', { value: { getCurrentPosition: (ok: (p: GeolocationPosition) => void) => { fix = ok } } })
    const ws = await startCall()
    expect(ws.sent[0]).toEqual({ type: 'start', lang: 'en', mode: 'walk' })
    ws.receive(ready('t1'))
    act(() => fix({ coords: { latitude: 21.2, longitude: 79.6, accuracy: 9 } } as GeolocationPosition))
    await waitFor(() => expect(ws.sent.some((m) => m.type === 'where')).toBe(true))
    expect(ws.sent.find((m) => m.type === 'where')).toEqual({ type: 'where', lat: 21.2, lon: 79.6, accuracy: 9 })
    ws.receive({ type: 'context', context: { ...CONTEXT, location: { ...CONTEXT.location, source: 'gps', accuracy_m: 9 } } })
    expect(await screen.findByText(/9\s*m/)).toBeInTheDocument()
  })
})

describe('a line that never connects', () => {
  beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }) })
  afterEach(() => { vi.useRealTimers() })

  it('is given up on and the farmer is told, instead of a spinner for as long as the browser likes', async () => {
    render(<MemoryRouter><FarmerProvider><Live /></FarmerProvider></MemoryRouter>)
    await userEvent.click(await screen.findByRole('button', { name: /start live check/i }))
    await waitFor(() => expect(FakeSocket.all.length).toBe(1))
    const ws = FakeSocket.all[0]            // never opens
    act(() => { vi.advanceTimersByTime(CONNECT_TIMEOUT_MS - 100) })
    expect(ws.readyState).toBe(0)
    act(() => { vi.advanceTimersByTime(200) })
    expect(ws.readyState).toBe(3)
    expect(await screen.findByText(/call with the AI dropped/i)).toBeInTheDocument()
    // The close the browser reports for it later counts for nothing.
    expect(ws.onclose).toBeNull()
  })

  it('is redialled when a dropped call cannot get back through, and End works throughout', async () => {
    const first = await startCall()
    first.receive(ready('t1'))
    first.drop()
    expect(await screen.findByText(/line dropped/i)).toBeInTheDocument()
    act(() => { vi.advanceTimersByTime(900) })
    await waitFor(() => expect(FakeSocket.all.length).toBe(2))
    const second = FakeSocket.all[1]        // dials, never answers
    act(() => { vi.advanceTimersByTime(CONNECT_TIMEOUT_MS + 100) })
    expect(second.readyState).toBe(3)
    act(() => { vi.advanceTimersByTime(1600) })
    await waitFor(() => expect(FakeSocket.all.length).toBe(3))
    // Still redialling, and the way out is there, over the top of it.
    const overlay = screen.getByText(/line dropped/i).parentElement!
    await userEvent.click(within(overlay).getByRole('button', { name: /^end$/i }))
    // The walk had begun, so the farmer is told it is gone rather than put
    // quietly back at the start as if it had been kept.
    expect(await screen.findByText(/call with the AI dropped/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /start live check/i })).toBeInTheDocument()
    expect(screen.queryByText(/line dropped/i)).not.toBeInTheDocument()
    act(() => { vi.advanceTimersByTime(60000) })
    expect(FakeSocket.all.length).toBe(3)
  })

  it('says the walk is lost when End is pressed on a redial while the answer was awaited', async () => {
    const first = await startCall()
    first.receive(ready('t1'))
    await userEvent.click(screen.getByRole('button', { name: /^end$/i }))   // ask for the summary
    expect(first.sent.at(-1)).toMatchObject({ type: 'finish' })
    first.drop()
    const overlay = (await screen.findByText(/line dropped/i)).parentElement!
    await userEvent.click(within(overlay).getByRole('button', { name: /^end$/i }))
    expect(await screen.findByText(/call with the AI dropped/i)).toBeInTheDocument()
    act(() => { vi.advanceTimersByTime(60000) })
    expect(FakeSocket.all.length).toBe(1)                                    // no redial after End
  })
})
