// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { CaseBundle, CaseMessage } from '../api/types'
import { Toasts } from '../ui/Toast'
import Compare from './Compare'
import { AskFarmer, ContactLog, FarmerSaid, NewsBanner, RecordAnswer } from './FarmerTalk'
import { GiveOpinion, SecondOpinion } from './SecondOpinion'

// The officer and the farmer on one case. The officer could send a farmer
// nothing but a verdict; these are the other things they can now do.

const api = vi.hoisted(() => ({
  askFarmer: vi.fn(), withdrawQuestion: vi.fn(), closeBetter: vi.fn(), addContact: vi.fn(),
  recordFollowup: vi.fn(), giveOpinion: vi.fn(), askColleague: vi.fn(),
  readyQuestions: async () => [
    { key: 'photo_close', kind: 'photo', text: 'Please send a close photo.', choices: [] },
    { key: 'sprayed', kind: 'choice', text: 'Have you sprayed?', choices: ['Yes', 'No'] },
  ],
}))
let me: { id: number; is_demo?: boolean }
vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ me }) }))
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return { ...real, api: { ...real.api, ...api } }
})

const message = (over: Partial<CaseMessage> = {}): CaseMessage => ({
  id: 1, key: 'sprayed', kind: 'choice', question: 'Have you sprayed?', asked_by: 'Dr. Kale', asked_at: '2026-12-30T10:00:00',
  seen_at: null, waiting: true, withdrawn: false, answered_at: null, answer: null, answer_name: null, answer_text: null,
  photo: null, reading: null, ...over,
} as unknown as CaseMessage)

const bundle = (over: Record<string, unknown> = {}) => ({
  case: { id: 5, status: 'open' }, model: { version: null, is_stub: false, hypotheses: [] },
  farmer_report: [], doubt_doctor: [], conversation: [], contacts: [], opinions: [], candidate_labels: [
    { id: 'rice_blast', name: 'Rice blast', tier: 'diagnosable', crop: 'rice' }], ...over,
}) as unknown as CaseBundle

const show = (node: React.ReactNode) => render(<MemoryRouter><Toasts>{node}</Toasts></MemoryRouter>)

beforeEach(() => {
  Object.values(api).forEach((f) => 'mockReset' in f && (f as ReturnType<typeof vi.fn>).mockReset().mockResolvedValue({}))
  me = { id: 1 }
})

describe('asking the farmer', () => {
  it('sends a ready question with one press, and not one already waiting', async () => {
    const changed = vi.fn()
    show(<AskFarmer b={bundle({ conversation: [message()] })} onChanged={changed} />)
    expect(await screen.findByRole('button', { name: 'Have you sprayed?' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Please send a close photo.' }))
    expect(api.askFarmer).toHaveBeenCalledWith(5, 'photo_close', 'en', undefined, null)
    await waitFor(() => expect(changed).toHaveBeenCalled())
  })

  it('stops at three questions waiting', async () => {
    show(<AskFarmer b={bundle({ conversation: [1, 2, 3].map((id) => message({ id })) })} onChanged={() => {}} />)
    expect(await screen.findByText(/three questions are waiting/i)).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('shows whether the farmer has opened a question, and the answer when it comes', () => {
    show(<FarmerSaid onChanged={() => {}} b={bundle({ conversation: [
      message(), message({ id: 2, waiting: false, question: 'How much?', answered_at: '2026-12-30T11:00:00', answer_name: 'About half' })] })} />)
    expect(screen.getByText('Not opened yet')).toBeInTheDocument()
    expect(screen.getByText('About half')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Take back' })).toHaveLength(1)
  })

  it('does not say a field check twice when it was asked from the case', () => {
    show(<FarmerSaid onChanged={() => {}} b={bundle({
      doubt_doctor: [{ cue_id: 'a', question: 'Is it spindle-shaped?', answer: 'yes' }],
      conversation: [message({ key: 'cue:a', question: 'Is it spindle-shaped?', waiting: false, answered_at: '2026-12-30T11:00:00', answer_name: 'Yes' })],
    })} />)
    expect(screen.getAllByText('Is it spindle-shaped?')).toHaveLength(1)
  })
})

describe("the farmer's news", () => {
  it('offers to close a case the farmer says is better, and only that one', async () => {
    const b = { news: { news: 'improved', news_at: '2026-12-30T10:00:00' } }
    const { unmount } = show(<NewsBanner b={bundle({ ...b, says_better: true })} onClosed={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Close the case' }))
    expect(api.closeBetter).toHaveBeenCalledWith(5)
    unmount()
    show(<NewsBanner b={bundle({ news: { news: 'got_worse', news_at: '2026-12-30T10:00:00' } })} onClosed={() => {}} />)
    expect(screen.getByText('The farmer says it is getting worse')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('a call written down', () => {
  it('saves a call nobody took with one press, and asks what was said after one that was', async () => {
    show(<ContactLog farmId={7} caseId={5} onDone={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Called, no answer' }))
    expect(api.addContact).toHaveBeenLastCalledWith(7, { kind: 'call', outcome: 'no_answer', note: null, case_id: 5 })
    await userEvent.click(screen.getByRole('button', { name: 'Called, spoke' }))
    await userEvent.type(screen.getByRole('textbox'), 'Rain last week')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(api.addContact).toHaveBeenLastCalledWith(7, { kind: 'call', outcome: 'reached', note: 'Rain last week', case_id: 5 })
  })

  it('records the answer only once both halves are known', async () => {
    api.recordFollowup.mockResolvedValue({ case_id: null })
    show(<RecordAnswer id={9} onDone={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Worse' }))
    expect(screen.getByRole('button', { name: 'Save the answer' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Not yet' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save the answer' }))
    expect(api.recordFollowup).toHaveBeenCalledWith(9, { response: 'got_worse', treated: 'no', note: null })
  })
})

describe('comparing the likely causes', () => {
  const evidence = {
    suggested: null, ruled_out: {},
    ask: [{ key: 'cue:a', question: 'Is it spindle-shaped?', yes: 'Rice blast', no: 'Brown spot' }],
    candidates: [
      { target: 'rice_blast', name: 'Rice blast', signature: 'Spindle spots.', photo: '/api/kb/photo/rice_blast', confidence: 0.34,
        signs: [{ source: 'field', supports: true, text: 'On the leaf?', answer: 'yes' }, { source: 'weather', supports: false, days: 1, needed: 4 }] },
      { target: 'rice_brown_spot', name: 'Brown spot', signature: 'Round spots.', photo: null, confidence: 0.2, signs: [] }],
  }

  it('lays the signs for and against beside each, and says when there are none', async () => {
    const choose = vi.fn()
    show(<Compare b={bundle({ evidence })} photo="/p.jpg" chosen="" onChoose={choose} onAsked={() => {}} />)
    const blast = screen.getByRole('heading', { name: 'Rice blast' }).closest('li')!
    expect(within(blast).getByLabelText('Speaks for it')).toBeInTheDocument()
    expect(within(blast).getByLabelText('Speaks against it')).toBeInTheDocument()
    const spot = screen.getByRole('heading', { name: 'Brown spot' }).closest('li')!
    expect(within(spot).getByText('Nothing on record for or against it.')).toBeInTheDocument()
    expect(within(spot).getByText('No reference photo')).toBeInTheDocument()
    await userEvent.click(within(spot).getByRole('button', { name: 'Choose this' }))
    expect(choose).toHaveBeenCalledWith('rice_brown_spot')
  })

  it('asks the farmer the check that would tell them apart', async () => {
    show(<Compare b={bundle({ evidence })} photo={undefined} chosen="" onAsked={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Ask the farmer' }))
    expect(api.askFarmer).toHaveBeenCalledWith(5, 'cue:a', 'en')
  })
})

describe('a farmer with three questions waiting', () => {
  it('is not asked a fourth from the comparison', () => {
    const ev = { suggested: null, ruled_out: {}, candidates: [], ask: [{ key: 'cue:b', question: 'Q?', yes: 'A', no: 'B' }] }
    show(<Compare photo={undefined} chosen="" onAsked={() => {}}
      b={bundle({ evidence: ev, conversation: ['a', 'c', 'd'].map((key, id) => message({ id, key })) })} />)
    expect(screen.getByRole('button', { name: 'Ask the farmer' })).toBeDisabled()
    expect(screen.getByText(/three questions are waiting/i)).toBeInTheDocument()
  })
})

describe('a second opinion', () => {
  const op = { id: 3, adviser_id: 2, adviser: 'Dr. Rao', asked_by: 'Dr. Kale', note: 'Look at the margin', label: null, name: null, reply: null, answered_at: null }

  it('says so when there is no colleague to ask', () => {
    show(<SecondOpinion b={bundle({ may_ask_colleague: false })} onChanged={() => {}} />)
    expect(screen.getByText('There is no other officer to ask yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('waits for the one asked, and shows what they said', () => {
    const { unmount } = show(<SecondOpinion b={bundle({ may_ask_colleague: true, opinions: [op] })} onChanged={() => {}} />)
    expect(screen.getByText('Waiting for Dr. Rao')).toBeInTheDocument()
    unmount()
    show(<SecondOpinion onChanged={() => {}} b={bundle({ may_ask_colleague: true,
      opinions: [{ ...op, name: 'Rice blast', reply: 'Clear margin.', answered_at: '2026-12-30T10:00:00' }] })} />)
    expect(screen.getByText('Dr. Rao: Rice blast')).toBeInTheDocument()
  })

  it('lets somebody else be asked once two days have gone by', () => {
    show(<SecondOpinion b={bundle({ may_ask_colleague: true, opinions: [{ ...op, overdue: true }] })} onChanged={() => {}} />)
    expect(screen.getByRole('button')).toBeInTheDocument()
  })

  it('takes the view asked for, and leaves', async () => {
    const sent = vi.fn()
    me = { id: 2 }
    show(<GiveOpinion b={bundle({ advising: true, opinions: [op] })} onSent={sent} />)
    expect(screen.getByText('“Look at the margin”')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByRole('combobox'), 'rice_blast')
    await userEvent.click(screen.getByRole('button', { name: 'Send my view' }))
    expect(api.giveOpinion).toHaveBeenCalledWith(5, 3, 'rice_blast', null, 'en')
    await waitFor(() => expect(sent).toHaveBeenCalled())
  })
})
