// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { MeasuredTally, ModelCard } from '../api/types'
import { ModelPanel } from './panels'

const tally = (n: number, advise: number, right: number, ci: [number, number]): MeasuredTally => ({
  n, advise, right, retake: 0, escalate: n - advise, clarify: 0, top1: right,
  advise_pct: Math.round((1000 * advise) / n) / 10, precision: right / advise, precision_ci: ci,
})

const CARD: ModelCard = {
  is_stub: false, model_version: 'm-1', backbone: 'efficientnet_v2_s', head: 'finetune',
  classes: ['cotton_wilt', 'rice_blast'], split: { train: 100, val: 20, test: 126 },
  test: { accuracy: 0.889, precision: 0.7, recall: 0.7, f1: 0.69, ece_before: 0.115, ece_after: 0.062 },
  gate_on_test: { n: 126, advise_pct: 88.9, clarify_pct: 0.8, escalate_pct: 10.3, accuracy_when_advised: 0.9732, clarify_pair_contains_truth: 0 },
  benchmark: [{ model: 'efficientnet_v2_s fine-tuned', val_f1: 0.8, accuracy: 0.897, precision: 0.9, recall: 0.9, f1: 0.896 }],
  photo_checks: { familiarity_enabled: true, other_plant_check_enabled: true },
  measured: {
    date: '2026-12-16', reported_on: 'test', fitted_on: 'val',
    overall: tally(6709, 4984, 4851, [0.9685, 0.9774]),
    icar_field: tally(126, 59, 57, [0.8846, 0.9907]),
    by_crop: { cotton: tally(891, 791, 778, [0.9721, 0.9904]), rice: tally(2753, 1509, 1443, [0.9447, 0.9655]) },
    learning: { maize_aphid: 7 },
    other_plants: tally(295, 3, 0, [0, 0.03]),
    other_plants_before: { n: 295, advise: 73 },
  },
}

const show = (m: ModelCard) => render(<MemoryRouter><ModelPanel m={m} /></MemoryRouter>)

describe('the officer model card', () => {
  it('shows every crop with its count and interval, not the 126 ICAR photos as the score', () => {
    show(CARD)
    expect(screen.getByText(/6,709 test photographs across the four crops/)).toBeInTheDocument()
    expect(screen.getByText('Cotton')).toBeInTheDocument()
    expect(screen.getByText('97.2%–99.0%')).toBeInTheDocument()
    expect(screen.getByText('ICAR field photos')).toBeInTheDocument()
    expect(screen.getByText(/3 of 295/)).toBeInTheDocument()
    expect(screen.getByText(/not this model's score/)).toBeInTheDocument()
    expect(screen.queryByText('best')).not.toBeInTheDocument()
  })

  it('says how it does on plants the check never saw, and without near copies, beside the good figure', () => {
    show({ ...CARD, measured: { ...CARD.measured!, no_near_copy: tally(5053, 3798, 3707, [0.9707, 0.9804]),
      other_plants_absent_from_bank: { beans: { n: 200, advise: 40 }, weeds: { n: 200, advise: 36 } } } })
    expect(screen.getByText(/76 of 400/)).toBeInTheDocument()
    expect(screen.getByText('Without near copies of training photos')).toBeInTheDocument()
  })

  it('says the old figure is rice and maize only when nothing was measured', () => {
    show({ ...CARD, measured: null })
    expect(screen.getByText(/rice and maize only; cotton and soybean are not in this figure/)).toBeInTheDocument()
  })

  it('names a class answered alone that fell short on the test photos, with its count', () => {
    show({ ...CARD, measured: { ...CARD.measured!, below_target: { rice_sheath_blight: { advised: 71, right: 61 } } } })
    expect(screen.getByText(/right less than 95% of the time on test photos/)).toBeInTheDocument()
    expect(screen.getByText(/61 of 71/)).toBeInTheDocument()
    show({ ...CARD })
    expect(screen.getAllByText(/right less than 95%/)).toHaveLength(1)
  })

  it('warns when the photo checks are not loaded', () => {
    show({ ...CARD, photo_checks: { familiarity_enabled: false, other_plant_check_enabled: true } })
    expect(screen.getByText(/every photo is going to an expert/)).toBeInTheDocument()
  })
})
