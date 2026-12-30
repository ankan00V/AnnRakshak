// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** The browser someone signs in from, as FingerprintJS (MIT) names it.
 *
 *  The id goes to the server, which keeps only a keyed hash of it
 *  (backend/app/browsers.py) and uses it to warn an officer of a sign-in from
 *  a new browser and, if they ask, to let this browser sign them in with one
 *  tap. A farmer's browser is read only when they choose one tap: ask for it
 *  after that press or tick, never as a screen opens.
 *
 *  It never blocks sign-in: no id (a blocker, an old browser, a slow phone)
 *  just means the one-time code, as before. Loaded only when needed, and with
 *  the library's usage ping off, so no request leaves for a third party. */
let pending: Promise<string | undefined> | null = null

export function deviceId(): Promise<string | undefined> {
  if (!pending) {
    pending = (async () => {
      try {
        const FingerprintJS = await import('@fingerprintjs/fingerprintjs')
        const agent = await FingerprintJS.load({ monitoring: false })
        const got = await Promise.race([agent.get(), new Promise<null>((r) => setTimeout(() => r(null), 3000))])
        return got?.visitorId
      } catch {
        return undefined
      }
    })()
    // A miss is not remembered: on a weak signal the library itself may not
    // have loaded, and the next try can.
    void pending.then((id) => { if (!id) pending = null })
  }
  return pending
}
