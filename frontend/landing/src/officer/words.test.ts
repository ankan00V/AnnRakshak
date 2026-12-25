// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { makeT } from '../lib/i18n'
import { fill } from './lang'
import { rereadSaid, type Say } from './words'

// What the supervisor is told after pressing "re-read". A press that read
// nothing used to say it had read every case it skipped.

const raw = makeT('en')
const t: Say['t'] = (key, vars) => fill(raw(key), vars)
const en: Say = { t, tn: (base, n, vars) => t(n === 1 ? `${base}One` : base, { n, ...vars }) }

describe('the re-read message', () => {
  it('does not claim a re-read for cases the model could not read', () => {
    const said = rereadSaid({ reread: 0, skipped: 2, left: 0, actions: {} }, en)
    expect(said).not.toMatch(/cases? read again/)
    expect(said).toMatch(/2 cases left as decided/)
  })

  it('says how many it read, and how many are still to go', () => {
    const said = rereadSaid({ reread: 3, skipped: 0, left: 5, actions: { now_confident: 1 } }, en)
    expect(said).toMatch(/^3 cases read again\. 1 the model is now sure of/)
    expect(said).toMatch(/5 more cases to go/)
    expect(said).toMatch(/no farmer was told anything/)
  })

  it('counts one case as one case, and says which photos were not of a crop', () => {
    const said = rereadSaid({ reread: 1, skipped: 1, left: 1, actions: { retake_suggested: 1 } }, en)
    expect(said).toMatch(/^1 case read again\. 0 the model is now sure of .*; 1 not a crop photo\./)
    expect(said).toMatch(/1 case left as decided/)
    expect(said).toMatch(/1 more case to go/)
  })

  it('says the queue is current when there was nothing to read', () => {
    expect(rereadSaid({ reread: 0, skipped: 0, left: 0, actions: {} }, en)).toBe(
      'Every open case was read by the model now deployed.')
  })
})
