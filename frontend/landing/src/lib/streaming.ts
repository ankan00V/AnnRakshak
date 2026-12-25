// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Keeping the service worker told which fields this window hears live.
 *
 *  A phone notification for a field this window is streaming is already a
 *  toast on screen, so the worker stays quiet for it (public/sw.js 'push').
 *  The worker used to be told only the field on screen when the stream
 *  opened, and each other field only once its first event had arrived — so
 *  that first event came as a toast and an OS notification both. And on a
 *  first load, before the worker controls the page, it was told nothing at
 *  all. Now the stream's opening 'fields' frame names every field it covers,
 *  and the list is sent again the moment a worker takes control. */

type Worker = Pick<ServiceWorkerContainer, 'controller' | 'addEventListener' | 'removeEventListener'>

export interface StreamTeller {
  /** The fields the stream says it covers. */
  covers: (farms: number[]) => void
  /** An event arrived for this field: covered, whatever the list said. */
  heard: (farm: number) => void
  /** The stream is up, or down; while it is down the phone must still ring. */
  up: () => void
  down: () => void
  close: () => void
}

export function streamTeller(sw: Worker | undefined, first: number): StreamTeller {
  let covered = [first]
  let live = false
  const post = () => sw?.controller?.postMessage({ type: 'streaming', farms: live ? covered : [] })
  sw?.addEventListener('controllerchange', post)
  return {
    covers: (farms) => {
      covered = [...new Set([first, ...farms])]
      post()
    },
    heard: (farm) => {
      if (covered.includes(farm)) return
      covered = [...covered, farm]
      post()
    },
    up: () => {
      live = true
      post()
    },
    down: () => {
      live = false
      post()
    },
    close: () => {
      live = false
      post()
      sw?.removeEventListener('controllerchange', post)
    },
  }
}
