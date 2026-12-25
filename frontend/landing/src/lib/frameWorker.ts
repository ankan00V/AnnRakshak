// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** The JPEG encoder for live-walk frames, run in a worker.
 *
 *  Encoding a frame with toDataURL on the page's own thread every 650 ms is
 *  what made the camera preview stutter on a cheap Android phone: the preview
 *  is drawn on that same thread. Here the frame arrives as an ImageBitmap,
 *  already scaled, is drawn on an OffscreenCanvas and encoded, and goes back
 *  as bytes, with the page's thread free the whole time.
 *
 *  `encode` is the whole of the work and is exported so it can be tested
 *  without a worker. */
export type EncodeRequest = { id: number; bitmap: ImageBitmap; quality: number }
export type EncodeReply = { id: number; jpeg: ArrayBuffer | null }

export async function encode(req: EncodeRequest): Promise<EncodeReply> {
  try {
    const canvas = new OffscreenCanvas(req.bitmap.width, req.bitmap.height)
    const ctx = canvas.getContext('2d')
    if (!ctx) return { id: req.id, jpeg: null }
    ctx.drawImage(req.bitmap, 0, 0)
    const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: req.quality })
    return { id: req.id, jpeg: await blob.arrayBuffer() }
  } catch {
    return { id: req.id, jpeg: null }
  } finally {
    req.bitmap.close()
  }
}

type WorkerScope = {
  onmessage: ((e: MessageEvent<EncodeRequest>) => void) | null
  postMessage(message: EncodeReply, transfer: Transferable[]): void
}

// Running as a worker (there is no window in one): answer the page.
if (typeof window === 'undefined' && typeof self !== 'undefined') {
  const scope = self as unknown as WorkerScope
  scope.onmessage = (e) => {
    void encode(e.data).then((reply) => scope.postMessage(reply, reply.jpeg ? [reply.jpeg] : []))
  }
}
