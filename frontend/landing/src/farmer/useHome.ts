// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { api } from '../api/client'
import { useAsync } from '../lib/hooks'
import { useFarmer } from './FarmerContext'

/** How long an answer from /home is taken as current. Home, Scan, Spray,
 *  Alerts, History and the live walk all open on it, and on 2G each tab tap
 *  reissued the farmer's heaviest request (weather and the warnings gathered
 *  up) while the copy already on screen was seconds old. Anything written
 *  since — a photo, an answer, a harvest — or pushed by the server ends the
 *  window early (lib/hooks.ts markStale), and reload() always asks. */
export const HOME_FRESH_MS = 60_000

/** The current field's /home, shared by every screen that needs it. */
export function useHome() {
  const { farmId, lang } = useFarmer()
  return useAsync((signal) => api.home(farmId!, lang, signal), [farmId, lang], ['home', farmId!, lang].join(':'),
    { freshMs: HOME_FRESH_MS })
}
