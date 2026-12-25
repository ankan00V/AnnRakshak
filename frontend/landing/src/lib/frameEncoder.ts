// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** A live-walk frame, cut from the camera preview (or a video being read) and
 *  sent to the server as bytes.
 *
 *  Each frame used to be drawn and encoded with toDataURL on the page's main
 *  thread, then base64'd into JSON: the preview stuttered every 650 ms on a
 *  cheap phone, and the uplink carried a third more than the photo. Now:
 *
 *   - where the browser has them (Chrome on Android does), the frame is scaled
 *     by createImageBitmap and encoded in a worker (frameWorker.ts);
 *   - elsewhere, canvas.toBlob, which encodes asynchronously;
 *   - and the bytes go as one binary WebSocket message behind a 13-byte
 *     header (packFrame), which backend/app/routers/live.py reads back. */
import type { EncodeReply } from './frameWorker'

/** How long a live-call line may sit "connecting" before it counts as dropped.
 *  A browser left to itself can take a minute or more to give up on a socket
 *  over a captive portal or one bar of signal, and the redials and the "call
 *  dropped" screen only ever started once it did: a farmer stared at a spinner. */
export const CONNECT_TIMEOUT_MS = 9000

/** The first byte of a binary frame message (live.py FRAME_TAG). */
export const FRAME_TAG = 0x01
const HEADER = 13

/** seq and, for a video, where in the file the frame is from, then the JPEG. */
export function packFrame(seq: number, at: number | null, jpeg: ArrayBuffer): ArrayBuffer {
  const out = new Uint8Array(HEADER + jpeg.byteLength)
  const head = new DataView(out.buffer)
  head.setUint8(0, FRAME_TAG)
  head.setUint32(1, seq >>> 0)
  head.setFloat64(5, at == null ? Number.NaN : at)
  out.set(new Uint8Array(jpeg), HEADER)
  return out.buffer
}

/** The inverse, for tests and for anything that has to read one back. */
export function unpackFrame(buf: ArrayBuffer): { seq: number; at: number | null; jpeg: Uint8Array } | null {
  if (buf.byteLength <= HEADER) return null
  const head = new DataView(buf)
  if (head.getUint8(0) !== FRAME_TAG) return null
  const at = head.getFloat64(5)
  return { seq: head.getUint32(1), at: Number.isNaN(at) ? null : at, jpeg: new Uint8Array(buf, HEADER) }
}

type Pending = (jpeg: ArrayBuffer | null) => void
let worker: Worker | null = null
let workerBroken = false
let nextId = 0
const waiting = new Map<number, Pending>()

function encoder(): Worker | null {
  if (workerBroken) return null
  if (worker) return worker
  if (typeof Worker === 'undefined' || typeof OffscreenCanvas === 'undefined' || typeof createImageBitmap !== 'function') {
    return null
  }
  try {
    worker = new Worker(new URL('./frameWorker.ts', import.meta.url), { type: 'module' })
  } catch {
    workerBroken = true
    return null
  }
  worker.onmessage = (e: MessageEvent<EncodeReply>) => {
    waiting.get(e.data.id)?.(e.data.jpeg)
    waiting.delete(e.data.id)
  }
  worker.onerror = () => {
    // A worker that cannot start (an old WebView, a blocked script) is given
    // up on for the session; the canvas path below does the same job.
    workerBroken = true
    worker?.terminate()
    worker = null
    for (const done of waiting.values()) done(null)
    waiting.clear()
  }
  return worker
}

/** For tests: forget the worker so the next frame decides again. */
export function resetEncoder(w: Worker | null = null) {
  worker?.terminate()
  worker = w
  workerBroken = false
  waiting.clear()
}

function size(w: number, h: number, maxSide: number) {
  const scale = Math.min(1, maxSide / Math.max(w, h))
  return { width: Math.max(1, Math.round(w * scale)), height: Math.max(1, Math.round(h * scale)) }
}

async function inWorker(w: Worker, v: HTMLVideoElement, maxSide: number, quality: number): Promise<ArrayBuffer | null> {
  const { width, height } = size(v.videoWidth, v.videoHeight, maxSide)
  const bitmap = await createImageBitmap(v, { resizeWidth: width, resizeHeight: height, resizeQuality: 'medium' })
  const id = ++nextId
  return new Promise((resolve) => {
    waiting.set(id, resolve)
    w.postMessage({ id, bitmap, quality }, [bitmap])
  })
}

function onCanvas(c: HTMLCanvasElement, v: HTMLVideoElement, maxSide: number, quality: number): Promise<ArrayBuffer | null> {
  const { width, height } = size(v.videoWidth, v.videoHeight, maxSide)
  c.width = width
  c.height = height
  const ctx = c.getContext('2d')
  if (!ctx) return Promise.resolve(null)
  ctx.drawImage(v, 0, 0, width, height)
  return new Promise((resolve) => {
    try {
      c.toBlob((b) => { void (b ? b.arrayBuffer().then(resolve, () => resolve(null)) : resolve(null)) }, 'image/jpeg', quality)
    } catch {
      resolve(null)   // a tainted canvas: never for our own camera or file
    }
  })
}

/** The frame now showing in `v`, as JPEG bytes no bigger than `maxSide`.
 *  `canvas` is used where the worker cannot be. Null when nothing came of it. */
export async function encodeFrame(v: HTMLVideoElement, maxSide: number, quality: number,
                                  canvas: HTMLCanvasElement): Promise<ArrayBuffer | null> {
  if (!v.videoWidth || !v.videoHeight) return null
  const w = encoder()
  if (w) {
    try {
      const jpeg = await inWorker(w, v, maxSide, quality)
      if (jpeg) return jpeg
    } catch {
      /* this frame could not be handed over: the canvas below takes it */
    }
  }
  return onCanvas(canvas, v, maxSide, quality)
}
