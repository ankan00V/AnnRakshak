// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { describe, expect, it } from 'vitest'
import type { IndentLine } from '../api/types'
import { makeT } from '../lib/i18n'
import { fill, type OT } from './lang'
import { orderLine, quantity } from './indent'

const raw = makeT('en')
const t: OT = (key, vars) => fill(raw(key), vars)
const line = (over: Partial<IndentLine>): IndentLine => ({
  input: 'Tricho-card T.j', pack: 'card', amount: 66, hectares: 4.35, quantity: '', order: 'order_now',
  arrives_by: '2027-02-04', lead_time_days: 45, lead_time_above: null, supply: null, ...over,
})

describe('the indent says what to order, in real units, and when', () => {
  it('counts cards where the catalogue gives a dose', () => {
    expect(quantity(line({}), t)).toBe('66 cards')
    expect(quantity(line({ amount: 1 }), t)).toBe('1 card')
  })

  it('gives the area, never a made-up unit, where it does not', () => {
    const q = quantity(line({ amount: null }), t)
    expect(q).toContain('4.35 ha')
    expect(q).not.toMatch(/acre-set|units/)
  })

  it('says order now and when it arrives, not "order by" a date six weeks off', () => {
    const said = orderLine(line({}), t, (iso) => iso)
    expect(said).toMatch(/^Order now/)
    expect(said).toContain('2027-02-04')
    expect(said).not.toMatch(/order by/i)
  })

  it('names the institute threshold when the notice applies only above it', () => {
    expect(orderLine(line({ order: 'order_now_if_above', amount: null, lead_time_above: 50 }), t, (iso) => iso))
      .toContain('50')
  })

  it('says nothing about timing for an input with no notice', () => {
    expect(orderLine(line({ order: null, arrives_by: null }), t, (iso) => iso)).toBeNull()
  })
})
