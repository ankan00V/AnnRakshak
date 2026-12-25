// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Downscale on the phone before upload: field networks are slow, and every
 *  retry of a photo is paid for out of a farmer's prepaid data.
 *
 *  The model reads ~300 px; the server keeps up to 1280 px for the officer who
 *  may have to look at it. 1024 px at JPEG quality 0.8 serves both at roughly
 *  half the bytes of the 1280 px / 0.88 this used to send. On a link the
 *  browser itself calls 2G, or with Data Saver on, 768 px: still well above
 *  what the model needs, and small enough to arrive before the upload times
 *  out. Falls back to the original if the browser cannot decode or re-encode
 *  it. */
export async function shrink(file: Blob, max = photoEdge(), quality = 0.8): Promise<Blob> {
  // Any failure — a HEIC Chrome cannot decode, a corrupt file, an old iOS
  // without createImageBitmap — sends the photo as it is rather than none.
  try {
    const bmp = await createImageBitmap(file)
    const scale = Math.min(1, max / Math.max(bmp.width, bmp.height))
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * scale)
    c.height = Math.round(bmp.height * scale)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    bmp.close?.()
    return await new Promise((res) => c.toBlob((b) => res(b ?? file), 'image/jpeg', quality))
  } catch {
    return file
  }
}

type Connection = { effectiveType?: string; saveData?: boolean }

/** The longest side to send, from what the browser knows of the link. The
 *  Network Information API is Chrome-on-Android only, which is the phone this
 *  is for; elsewhere it is absent and the ordinary size is used. */
export function photoEdge(): number {
  const c = (navigator as Navigator & { connection?: Connection }).connection
  if (c?.saveData || c?.effectiveType === '2g' || c?.effectiveType === 'slow-2g') return 768
  return 1024
}
