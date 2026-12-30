// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import { makeT } from '../../lib/i18n'
import { TRIGGER_ICON } from './AlertCard'

/** Every trigger the server writes on an alert (backend: engine/risk.py,
 *  services.propagate, office.issue). The card printed "trig_officer" to
 *  farmers for every advisory the district office sent, because only the
 *  risk engine's triggers had words. */
const SERVER_TRIGGERS = ['weather', 'weather+phenology', 'phenology', 'trap', 'spread', 'officer', 'inspection']

describe('an alert card names where its warning came from', () => {
  for (const lang of ['en'] as const) {
    const t = makeT(lang)
    for (const trig of SERVER_TRIGGERS) {
      it(`has words and an icon for ${trig}`, () => {
        expect(t(`trig_${trig}`)).not.toBe(`trig_${trig}`)
        expect(TRIGGER_ICON[trig]).toBeTruthy()
      })
    }
  }
})
