// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../api/client'
import type { CaseBundle, FarmerContact, LabReferral, PlantClinic } from '../api/types'
import { CaseView } from './ExpertConsole'

// The officer's half of a laboratory referral: name the clinic, wait without
// losing the case, write down what came back, and have a way out when nothing
// does. Ticking a box used to be all of it.

const calls = { resolve: vi.fn(), result: vi.fn(), withdraw: vi.fn(), opinion: vi.fn() }
let offline = false
let bundle: CaseBundle
let me: { id: number; name: string; is_demo?: boolean; profile?: { supervisor: boolean } }

vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ me }) }))
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      caseBundle: async () => { if (offline) throw new ApiError(0, 'offline'); return bundle },
      addContact: async () => ({}),
      giveOpinion: (...a: unknown[]) => calls.opinion(...a),
      officers: async () => [],
      resolveCase: (...a: unknown[]) => calls.resolve(...a),
      recordLabResult: (...a: unknown[]) => calls.result(...a),
      withdrawReferral: (...a: unknown[]) => calls.withdraw(...a),
    },
  }
})

const clinic = (id: string, name: string, near: boolean): PlantClinic => ({
  id, kind: 'kvk', name, district: near ? 'Bhandara' : 'Pune', address: `${name}, address`, phone: '07186-236343',
  email: null, source: 'pdkv.ac.in', university: null, in_district: near,
})
const sakoli = clinic('kvk_sakoli', 'KVK Sakoli', true)
const target = (id: string, name: string) => ({ id, name, tier: 'diagnosable', crop: 'rice' })

const referral = (over: Partial<LabReferral> = {}): LabReferral => ({
  id: 1, status: 'pending', lab: sakoli, referred_by: 'Dr. Kale', referred_at: null, sampling_steps: [],
  result_label: null, result_name: null, result_notes: null, result_notes_translated: false,
  result_by: null, result_at: null, ...over,
})

function show(status: string, lab_referral: LabReferral | null, contact: FarmerContact = {}, over: Partial<CaseBundle> = {}) {
  bundle = {
    case: { id: 5, status, reason: 'BELOW_GATE', queue_position: 1, assigned_to: 1,
      assigned_name: 'Dr. Kale', respond_by: null, handovers: 0, created_at: null },
    farm: { id: 1, farmer_name: 'Sunita', crop: 'rice', crop_name: 'Rice', district: 'Bhandara',
      stage_name: 'Tillering', das: 40, area_acres: 2, ...contact },
    problem: { id: 1, severity: 'medium', status: 'open' },
    photos: [], heatmaps: [],
    model: { version: null, is_stub: false, gate_reason: 'BELOW_GATE', hypotheses: [] },
    doubt_doctor: [], farmer_report: [], followups: [], trap_readings: [], recent_alerts: [], farm_history: [],
    candidate_labels: [target('rice_blast', 'Rice blast'), target('rice_brown_spot', 'Brown spot')],
    icar_referral: [], satellite: null, labs: [sakoli, clinic('kvk_baramati', 'KVK Baramati', false)], lab_referral, ...over,
  } as unknown as CaseBundle
  return render(
    <MemoryRouter><CaseView id={5} onBack={() => {}} onResolved={() => {}} onHandedOff={() => {}} onTake={() => {}} onSetAside={() => {}} /></MemoryRouter>,
  )
}

beforeEach(() => {
  Object.values(calls).forEach((f) => f.mockReset())
  me = { id: 1, name: 'Dr. Kale' }
  offline = false
})

describe('sending a sample to a laboratory', () => {
  it('names the clinic in the farmer\'s own district and sends that one', async () => {
    calls.resolve.mockResolvedValue({ verdict: 'confirmed', spread_alerts: 0, lab_referral: referral() })
    show('open', null)
    await userEvent.click(await screen.findByRole('checkbox', { name: /refer sample/i }))
    const where = screen.getByLabelText(/where the sample goes/i)
    expect(where).toHaveValue('kvk_sakoli')
    expect(screen.getByText('KVK Sakoli, address')).toBeInTheDocument()

    const verdict = screen.getAllByRole('combobox').find((s) => s !== where)!
    await userEvent.selectOptions(verdict, 'rice_blast')
    const send = screen.getByRole('button', { name: /correct and send/i })
    expect(send).toBeDisabled()   // a decision says what it rests on
    await userEvent.click(screen.getByRole('button', { name: 'The photo' }))
    await userEvent.click(send)
    expect(calls.resolve).toHaveBeenCalledWith(5, expect.objectContaining({
      reasons: ['photo'],
      final_label: 'rice_blast', referred_to_lab: true, lab_id: 'kvk_sakoli',
    }))
  })

  it('asks what the laboratory found, not for a second verdict, while the case waits', async () => {
    calls.result.mockResolvedValue({ ...referral({ status: 'result_recorded' }), label_changed: true })
    show('pending_lab', referral())
    expect(await screen.findByText('With the laboratory')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /refer sample/i })).not.toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText(/laboratory's finding/i), 'rice_brown_spot')
    await userEvent.type(screen.getByLabelText(/report notes/i), 'Bipolaris on culture')
    await userEvent.click(screen.getByRole('button', { name: /record the result/i }))
    expect(calls.result).toHaveBeenCalledWith(5, 'rice_brown_spot', 'Bipolaris on culture', null)
  })

  it('goes on saying what the result changed after the case has reloaded', async () => {
    const recorded = referral({ status: 'result_recorded', result_label: 'rice_brown_spot', result_name: 'Brown spot' })
    calls.result.mockImplementation(async () => {
      bundle = { ...bundle, case: { ...bundle.case, status: 'resolved' }, lab_referral: recorded }
      return { ...recorded, label_changed: true, case_open: false }
    })
    show('pending_lab', referral())
    await userEvent.selectOptions(await screen.findByLabelText(/laboratory's finding/i), 'rice_brown_spot')
    await userEvent.click(screen.getByRole('button', { name: /record the result/i }))
    expect(await screen.findByText('Laboratory referral')).toBeInTheDocument()     // the reload has landed
    expect(screen.getByText(/the laboratory disagreed/i)).toBeInTheDocument()
    expect(screen.getByText(/the case is closed/i)).toBeInTheDocument()
  })

  it('does not say a result closes a case the farmer has called worse', async () => {
    const recorded = referral({ status: 'result_recorded', result_label: 'rice_blast', result_name: 'Rice blast' })
    calls.result.mockImplementation(async () => {
      bundle = { ...bundle, lab_referral: recorded }
      return { ...recorded, label_changed: false, case_open: true }
    })
    show('open', referral())
    expect(await screen.findByText(/the case stays open/i)).toBeInTheDocument()
    expect(screen.queryByText(/closes the case/i)).not.toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText(/laboratory's finding/i), 'rice_blast')
    await userEvent.click(screen.getByRole('button', { name: /record the result/i }))
    expect(await screen.findByText(/the case is still open/i)).toBeInTheDocument()
    expect(await screen.findByText('Your decision')).toBeInTheDocument()
  })

  it('lets the desk stop waiting when no result is coming', async () => {
    calls.withdraw.mockResolvedValue({ id: 5, status: 'open' })
    show('pending_lab', referral())
    await userEvent.type(await screen.findByLabelText(/report notes/i), 'Sample rotted')
    await userEvent.click(screen.getByRole('button', { name: /no result is coming/i }))
    await waitFor(() => expect(calls.withdraw).toHaveBeenCalledWith(5, 'Sample rotted'))
    expect(calls.result).not.toHaveBeenCalled()
  })

  it('offers both forms, and no second sample, when a waiting crop got worse', async () => {
    show('open', referral())
    expect(await screen.findByText(/a sample is already with KVK Sakoli/i)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /refer sample/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /record the result/i })).toBeInTheDocument()
  })
})

describe('the farmer\'s number', () => {
  it('rings from the case it belongs to', async () => {
    show('open', null, { phone: '+91 98123 45678', phone_held: null })
    expect(await screen.findByRole('link', { name: 'Call Sunita' })).toHaveAttribute('href', 'tel:+919812345678')
  })

  it('says what would bring it, not that there is none, on a case nobody has taken', async () => {
    show('open', null, { phone: null, phone_held: 'take_case' })
    expect(await screen.findByText(/take this case to see the farmer's number/i)).toBeInTheDocument()
    expect(screen.queryByText(/no phone number on record/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Call Sunita' })).not.toBeInTheDocument()
  })

  it('says whose it is on a colleague\'s case', async () => {
    show('open', null, { phone: null, phone_held: 'not_yours' })
    expect(await screen.findByText(/only the officer who has this case/i)).toBeInTheDocument()
  })
})

// Every visitor who presses "demo officer" is one account. What it wrote on a
// case was read by the next visitor as the expert's answer.
describe('the shared demo officer on a case', () => {
  beforeEach(() => { me = { id: 99, name: 'Demo expert', is_demo: true, profile: { supervisor: true } } })

  const registers = () => expect(screen.getByRole('link', { name: /register as an officer/i }))
    .toHaveAttribute('href', '/signup/expert')

  it('sees the whole decision, and registration where the button would be', async () => {
    show('open', null)
    expect(await screen.findByText('Your decision')).toBeInTheDocument()
    expect(screen.getByLabelText(/final diagnosis/i)).toBeInTheDocument()
    registers()
    expect(screen.queryByRole('button', { name: /resolve|send|confirm the/i })).not.toBeInTheDocument()
  })

  it('is not offered to take a case, set it aside or hand it on', async () => {
    show('open', null)
    await screen.findByText('Your decision')
    for (const name of [/take/i, /set aside/i, /with dr\. kale/i]) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('reads a sample\'s form and cannot record or withdraw its result', async () => {
    show('pending_lab', referral())
    expect(await screen.findByLabelText(/laboratory's finding/i)).toBeInTheDocument()
    registers()
    expect(screen.queryByRole('button', { name: /record the result|no result is coming/i })).not.toBeInTheDocument()
  })

  it('cannot save a change to a verdict', async () => {
    show('resolved', null)
    bundle.verdict = { verdict: 'confirmed', final_label: 'rice_blast', model_label: 'rice_blast', final_name: 'Rice blast',
      expert_name: 'Dr. Kale', notes: null, referred_to_lab: false, on: null, amended_at: null }
    await userEvent.click(await screen.findByRole('button', { name: /amend/i }))
    registers()
    expect(screen.queryByRole('button', { name: /save/i })).not.toBeInTheDocument()
  })
})

it('starts a change to a verdict from the note the farmer reads now', async () => {
  // It opened empty and sent nothing, so correcting only the name wiped the
  // expert's advice off the farmer's screen.
  me = { id: 1, name: 'Dr. Kale', profile: { supervisor: true } }
  show('resolved', null)
  bundle.verdict = { verdict: 'confirmed', final_label: 'rice_blast', model_label: 'rice_blast', final_name: 'Rice blast',
    expert_name: 'Dr. Kale', notes: 'Drain the field.', referred_to_lab: false, on: null, amended_at: null }
  await userEvent.click(await screen.findByRole('button', { name: /amend/i }))
  expect(screen.getByDisplayValue('Drain the field.')).toBeInTheDocument()
})

it('offers an ordinary officer everything the demo officer is not', async () => {
  show('open', null)
  await screen.findByText('Your decision')
  for (const name of [/take/i, /set aside/i, /with dr\. kale/i]) {
    expect(screen.getByRole('button', { name })).toBeInTheDocument()
  }
  expect(screen.queryByRole('link', { name: /register as an officer/i })).not.toBeInTheDocument()
})

it('reads back the answer on a resolved case: what, by whom, in which year, and what the model had said', async () => {
  show('resolved', null)
  bundle.verdict = { verdict: 'corrected', final_label: 'rice_brown_spot', model_label: 'rice_blast', final_name: 'Brown spot',
    expert_name: 'Dr. Kale', notes: 'Drain the field.\nSpray in the evening.', referred_to_lab: true, on: '2025-08-14T10:00:00', amended_at: null }
  expect(await screen.findByText('Brown spot')).toBeInTheDocument()
  expect(screen.getByText(/corrected by dr\. kale on 14 aug.* 2025/i)).toBeInTheDocument()
  expect(screen.getByText(/the model said: rice blast/i)).toBeInTheDocument()
  expect(screen.getByText(/drain the field/i)).toHaveClass('whitespace-pre-line')
  expect(screen.getByText(/sample referred to a lab/i)).toBeInTheDocument()
  expect(screen.queryByText('Your decision')).not.toBeInTheDocument()
})

describe('the case page, when things around it change', () => {
  const asked = { id: 8, asked_by: 'Dr. Rao', adviser_id: 1, adviser: 'Dr. Kale', note: 'The margin?', label: null, name: null, reply: null, answered_at: null }

  it('keeps a decision half made when the case cannot be read again', async () => {
    show('open', null)
    const pick = await screen.findByRole('combobox', { name: /diagnosis/i })
    await userEvent.selectOptions(pick, 'rice_blast')
    offline = true
    await userEvent.click(screen.getByRole('button', { name: 'Called, no answer' }))
    expect(await screen.findByRole('button', { name: /try again/i })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: /diagnosis/i })).toHaveValue('rice_blast')
  })

  it('gives whoever is asked somewhere to say it, though the case is theirs to work too', async () => {
    show('open', null, {}, { advising: false, my_opinion_asked: true, opinions: [asked] })
    expect(await screen.findByRole('button', { name: 'Send my view' })).toBeInTheDocument()
    expect(screen.queryByText('Waiting for Dr. Kale')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sunita' })).toBeInTheDocument()
  })

  it('does not send an adviser to a field they may not open', async () => {
    show('open', null, {}, { advising: true, my_opinion_asked: true, opinions: [asked] })
    expect(await screen.findByText('Sunita')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Sunita' })).not.toBeInTheDocument()
  })

  it('says how a case with no verdict ended', async () => {
    show('resolved', null, {}, { closed_better: { by: 'Dr. Rao', at: '2026-12-30T10:00:00' } })
    expect(await screen.findByText('Closed: the farmer said it is better')).toBeInTheDocument()
    expect(screen.getByText(/Dr\. Rao · /)).toBeInTheDocument()
  })

  it('does not say the AI was unsure of a photo it never had', async () => {
    const unsure = 'The AI was not sure, so nothing is chosen for you.'
    const { unmount } = show('open', null)
    await screen.findByRole('combobox', { name: /diagnosis/i })
    expect(screen.queryByText(unsure)).not.toBeInTheDocument()
    unmount()
    show('open', null, {}, { model: { version: 'v', is_stub: false, gate_reason: 'BELOW_GATE',
      hypotheses: [{ id: 'rice_blast', name: 'Rice blast', confidence: 0.3 }] } } as unknown as Partial<CaseBundle>)
    expect(await screen.findByText(unsure)).toBeInTheDocument()
  })
})
