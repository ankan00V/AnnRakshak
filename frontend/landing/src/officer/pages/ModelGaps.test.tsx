// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { api } from '../../api/client'
import { makeT } from '../../lib/i18n'
import ModelGaps from './ModelGaps'

// An officer reads the notes of the fields they may open and only counts for
// the rest: the server leaves the words out, and the page says how many there
// are and where, so the backlog is still whole.
const t = makeT('en')
const never = () => new Promise<never>(() => {})

vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, gaps: vi.fn(), summary: vi.fn() } }
})

const row = { id: 1, case_id: 9, on: '2026-10-01', district: 'Bhandara', crop: 'rice', model_label: null,
  expert: 'Dr. Kale', note: 'Zinc, not blast', referred_to_lab: false }

const summary = { gate_outcomes: {}, escalation_reasons: {}, accuracy_by_label: [], top_targets: [] } as unknown as
  Awaited<ReturnType<typeof api.summary>>

beforeEach(() => { vi.stubGlobal('fetch', never); vi.mocked(api.summary).mockResolvedValue(summary) })
afterEach(() => vi.unstubAllGlobals())
const show = () => render(<MemoryRouter><ModelGaps /></MemoryRouter>)

describe('what the model cannot name', () => {
  it('shows the notes here and the counts elsewhere', async () => {
    vi.mocked(api.gaps).mockResolvedValue({ total: 3, rows: [row], elsewhere: [{ district: 'Pune', crop: 'maize', cases: 2 }], for_training: null })
    show()
    expect(await screen.findByText(/Zinc, not blast/)).toBeInTheDocument()
    expect(screen.getByText(t('offGapsElsewhere'))).toBeInTheDocument()
    expect(screen.getByText('Pune').closest('li')).toHaveTextContent('2')
    expect(screen.queryByText(/The newest/)).not.toBeInTheDocument()   // all of theirs are listed
  })
  it('does not say there is nothing when it is all elsewhere', async () => {
    vi.mocked(api.gaps).mockResolvedValue({ total: 2, rows: [], elsewhere: [{ district: 'Pune', crop: 'maize', cases: 2 }], for_training: null })
    show()
    expect(await screen.findByText(t('offGapsElsewhere'))).toBeInTheDocument()
    expect(screen.queryByText(t('offNothingUnnamed'))).not.toBeInTheDocument()
  })
})

describe('what the experts’ verdicts are for', () => {
  const gaps = (for_training: number | null) => ({ total: 0, rows: [], elsewhere: [], for_training })

  it('says how many labelled field photos the next model can learn from', async () => {
    vi.mocked(api.gaps).mockResolvedValue(gaps(12))
    show()
    expect(await screen.findByText('Field photos with an expert’s label: 12')).toBeInTheDocument()
  })
  it('says nothing about training in the demo office', async () => {
    vi.mocked(api.gaps).mockResolvedValue(gaps(null))
    show()
    expect(await screen.findByText(t('offNothingUnnamed'))).toBeInTheDocument()
    expect(screen.queryByText(t('offTrainPhotosSub'))).not.toBeInTheDocument()
  })
})
