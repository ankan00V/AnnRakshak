// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { atLevelNotYet, trapRuleLabel } from './traps'
import { makeT } from './i18n'

// The bollworm rules alert after three nights in a row at eight moths a trap.
// The form said a catch at the level shown alerts and showed only the eight,
// so a farmer who recorded one bad night was answered "Recorded" and nothing
// else: the label has to carry the run, and the answer has to say it.

const en = makeT('en')
const bollworm = { per: 'night' as const, etl: 8, nights: 3 }

describe('the trap form', () => {
  it('shows the run of nights beside a nightly level', () => {
    expect(trapRuleLabel(bollworm, en)).toBe(' · warning at 8 per trap per night, 3 nights in a row')
  })

  it('shows no run for a weekly level or the first moths', () => {
    expect(trapRuleLabel({ per: 'week', etl: 25 }, en)).toBe(' · warning at 25 per trap per week')
    expect(trapRuleLabel({ per: 'arrival', etl: null }, en)).toBe(' · first moths = alert')
    expect(trapRuleLabel(null, en)).toBe('')
  })

  it('says so when one night reaches a level that needs three', () => {
    expect(atLevelNotYet(bollworm, 30, 3)).toBe(true)
    expect(atLevelNotYet(bollworm, 12, 3)).toBe(false)
    expect(atLevelNotYet({ ...bollworm, nights: 1 }, 30, 3)).toBe(false)
    expect(atLevelNotYet({ per: 'week', etl: 25 }, 90, 3)).toBe(false)
  })
})
