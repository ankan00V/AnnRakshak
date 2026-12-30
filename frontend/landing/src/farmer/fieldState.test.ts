// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { AlertView, ProblemView } from '../api/types'
import { fieldState } from './fieldState'

// The badge on Home is the largest claim the app makes about a field. These
// pin that it is never kinder than the problem list under it.
const NOW = new Date('2026-12-20T06:00:00Z')

const problem = (over: Partial<ProblemView>): ProblemView => ({
  id: 1, farm_id: 1, status: 'open', severity: 'medium', opened_at: '2026-12-19T09:00:00',
  target: 'rice_blast', name: 'Rice blast', image_url: null, gate_outcome: 'advise', gate_reason: 'OK',
  confidence: 0.9, is_stub: false, advisory_source: 'model', advisory: null, case: null, expert: null,
  followup: null, ...over,
}) as ProblemView

const alert = (level: AlertView['level']): AlertView => ({
  id: 1, farm_id: 1, target: 'rice_blast', name: 'Rice blast', crop: 'rice', tier: 'diagnosable',
  trigger: 'weather', level, reason: '', tasks: [], issued_on: '2026-12-20', outcome: null, can_photo: true,
})

describe('what the field badge on Home may say', () => {
  it('says under treatment, never healthy, for a disease advised yesterday', () => {
    expect(fieldState([problem({})], [], NOW)).toBe('treating')
  })

  it('asks for attention while an officer has the case', () => {
    expect(fieldState([problem({ advisory_source: null, case: { status: 'open' } as ProblemView['case'] })], [], NOW))
      .toBe('attention')
  })

  it('asks for attention while the photo check still has a question for the farmer', () => {
    expect(fieldState([problem({ gate_outcome: 'clarify', advisory_source: null })], [], NOW)).toBe('attention')
  })

  it('asks for attention for a medium warning, not only a high one', () => {
    expect(fieldState([], [alert('medium')], NOW)).toBe('attention')
    expect(fieldState([], [alert('high')], NOW)).toBe('attention')
  })

  it('claims nothing about a crop it has not seen: no warnings, not healthy', () => {
    expect(fieldState([], [], NOW)).toBe('quiet')
    expect(fieldState([], [alert('low')], NOW)).toBe('quiet')
    expect(fieldState([problem({ status: 'resolved', target: 'rice_blast' })], [], NOW)).toBe('quiet')
  })

  it('says healthy only after a recent healthy photo', () => {
    const healthy = problem({ status: 'resolved', target: 'rice_healthy', advisory_source: null })
    expect(fieldState([healthy], [], NOW)).toBe('healthy')
    expect(fieldState([{ ...healthy, opened_at: '2026-11-20T09:00:00' }], [], NOW)).toBe('quiet')
  })

  it('takes an expert who called it healthy at their word', () => {
    const cleared = problem({
      status: 'resolved', target: null, advisory_source: null,
      expert: { verdict: 'rejected', final_label: 'healthy', expert_name: 'A', by_laboratory: false, notes: null, referred_to_lab: false },
    })
    expect(fieldState([cleared], [], NOW)).toBe('healthy')
  })

  it('lets the newest check decide, and ignores photos that came to nothing', () => {
    const oldHealthy = problem({ id: 1, status: 'resolved', target: 'rice_healthy', opened_at: '2026-12-10T09:00:00' })
    const newDisease = problem({ id: 2, status: 'resolved', target: 'rice_blast', opened_at: '2026-12-18T09:00:00' })
    expect(fieldState([newDisease, oldHealthy], [], NOW)).toBe('quiet')
    const blurry = problem({ id: 3, status: 'resolved', target: null, gate_outcome: 'retake', opened_at: '2026-12-19T09:00:00' })
    expect(fieldState([blurry, oldHealthy], [], NOW)).toBe('healthy')
  })
})
