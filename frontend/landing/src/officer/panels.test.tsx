// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Summary } from '../api/types'
import { Kpis } from './panels'

// The demo line's verdicts are the dataset's labels and its inspections are
// random draws (backend/demo_story.py). An officer, or a judge, reading the
// headline numbers must be told that, and a real district must not be.
const summary = (demo: boolean): Summary => ({
  generated_at: '2026-12-13T00:00:00Z',
  includes_demo_data: demo,
  model: { is_stub: false, model_version: 'v' },
  totals: {
    farms: 4, diagnoses: 12, open_cases: 2, resolved_cases: 6, confirmed: 4, corrected: 2,
    field_accuracy: 0.667, alerts_issued: 9, alerts_answered: 5, alerts_found: 3, referred_to_lab: 0,
  },
  gate_outcomes: { advise: 5 }, escalation_reasons: {}, alerts_by_trigger: {},
  by_district: [], top_targets: [],
} as unknown as Summary)

const show = (demo: boolean) => render(<MemoryRouter><Kpis s={summary(demo)} /></MemoryRouter>)

describe('the headline figures', () => {
  it('are labelled demonstration data, and the inspections simulated, on the demo line', () => {
    show(true)
    expect(screen.getByText('Demonstration data')).toBeInTheDocument()
    expect(screen.getByText(/5 inspected \(simulated\)/)).toBeInTheDocument()
    expect(screen.getByText(/by the dataset's own label/)).toBeInTheDocument()
  })

  it("carry no such label on a district's own record", () => {
    show(false)
    expect(screen.queryByText('Demonstration data')).not.toBeInTheDocument()
    expect(screen.queryByText(/simulated/)).not.toBeInTheDocument()
    expect(screen.getByText(/5 inspected · 60% found something/)).toBeInTheDocument()
  })
})
