import { useEffect } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { DiagnoseResult, GateOutcome } from '../../api/types'
import { FarmerProvider, useFarmer } from '../FarmerContext'
import { LANG_KEY } from '../../lib/i18n'
import Result from './Result'

// "Never a confident wrong answer" and "labelled stub" are the two promises
// this screen keeps. Advice belongs to one gate outcome only, and a stub must
// never look like a diagnosis.
const clarify = vi.fn()
const exampleAnswer = vi.fn()
const escalate = vi.fn()
const example = vi.fn()
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api, farms: async () => [], problemResult: async () => ({}),
      clarify: (...a: unknown[]) => clarify(...a),
      exampleAnswer: (...a: unknown[]) => exampleAnswer(...a),
      escalate: (...a: unknown[]) => escalate(...a),
      example: (...a: unknown[]) => example(...a),
    },
  }
})

const result = (outcome: GateOutcome, over: Partial<DiagnoseResult> = {}): DiagnoseResult => ({
  problem_id: 1, image_url: null, is_stub: false, model_version: 'test',
  gate: {
    outcome, reason: 'OK', confidence: 0.91, threshold: 0.7,
    alternatives: [{ id: 'rice_blast', name: 'Rice blast', confidence: 0.91 }],
  },
  message: 'A message for this outcome.',
  clarify: { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] },
  advisory: {
    target: 'rice_blast', name: 'Rice blast', signature: 'Spindle lesions with grey centres',
    what_to_check: 'Check the upper leaves of 10 plants.', what_to_avoid: [],
    ladder: [], expert_trigger: '', citations: [], icar_options: [],
  },
  ...over,
} as unknown as DiagnoseResult)

function Seed({ r }: { r: DiagnoseResult }) {
  const { setResult } = useFarmer()
  useEffect(() => { setResult(r) }, [r, setResult])
  return null
}

/** The language picker, as the app bar offers it on every screen. */
function SwitchTo({ lang }: { lang: 'hi' }) {
  const { setLang } = useFarmer()
  return <button onClick={() => setLang(lang)}>switch language</button>
}

function show(r: DiagnoseResult) {
  return render(
    <MemoryRouter>
      <FarmerProvider><Seed r={r} /><SwitchTo lang="hi" /><Result /></FarmerProvider>
    </MemoryRouter>,
  )
}

describe('what the confidence gate is allowed to show', () => {
  it('gives the advisory when the gate says advise', async () => {
    show(result('advise'))
    expect(await screen.findByText('Rice blast')).toBeInTheDocument()
    expect(screen.getByText(/spindle lesions/i)).toBeInTheDocument()
  })

  it.each<GateOutcome>(['clarify', 'escalate', 'retake'])(
    'shows no advisory when the gate says %s', async (outcome) => {
      // The advisory object is present on the result either way — the gate,
      // not the payload, decides whether a farmer is told to act on it.
      show(result(outcome))
      // Every outcome renders the way back, so that is what says the screen
      // has settled — each branch below it shows something different.
      await screen.findByRole('button', { name: /back|पीछे|मागे/i })
      expect(screen.queryByText(/spindle lesions/i)).not.toBeInTheDocument()
    },
  )

  it('marks a stub model, so a demo never reads as a diagnosis', async () => {
    show(result('advise', { is_stub: true, image_url: '/media/x.jpg' }))
    expect(await screen.findByText(/demo|stub/i)).toBeInTheDocument()
  })
})

// A sample photo opened on a shared demo field: the model and the gate are
// real, nothing was saved. The screen must say so first, and must not offer
// a thing that acts on a saved check: no expert asked, no spray check, no
// Doubt Doctor answer recorded against a problem that does not exist.
describe('an example result', () => {
  const EXAMPLE = { url: '/samples/rice_blast/x.jpg', source_name: 'ICAR', true_name: 'Rice blast' }
  const ex = (outcome: GateOutcome, over: Partial<DiagnoseResult> = {}) =>
    result(outcome, { problem_id: null, example: EXAMPLE, ...over })

  beforeEach(() => {
    clarify.mockReset()
    exampleAnswer.mockReset()
    escalate.mockReset()
    example.mockReset()
    localStorage.setItem('ar.farm', '4')
    localStorage.removeItem(LANG_KEY)
  })

  it('says it is an example, from which set, and that nothing was kept', async () => {
    show(ex('advise'))
    expect(await screen.findByText(/example — nothing saved or sent/i)).toBeInTheDocument()
    expect(screen.getByText('The ICAR photo set labels this photo “Rice blast”.')).toBeInTheDocument()
  })

  it('offers no expert and no spray check on advice, only another photo', async () => {
    show(ex('advise'))
    await screen.findByText(/spindle lesions/i)
    expect(screen.queryByRole('button', { name: /ask an expert/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /pesticide bottle/i })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /check another photo/i })).toHaveAttribute('href', '/app/scan')
  })

  it('says an expert would be asked, not that one was', async () => {
    show(ex('escalate'))
    expect(await screen.findByText('This would go to an expert')).toBeInTheDocument()
    expect(screen.queryByText(/sent to an agriculture expert/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/do not spray until the expert replies/i)).not.toBeInTheDocument()
  })

  it('answers the Doubt Doctor without recording the answer anywhere', async () => {
    exampleAnswer.mockResolvedValue({
      problem_id: null, outcome: 'escalate',
      message: "That's all right — I won't guess. If this were a photo of your own field, an expert would look at it.",
    })
    show(ex('clarify', { clarify: { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] } }))
    await userEvent.click(await screen.findByRole('button', { name: 'Yes' }))
    expect(exampleAnswer).toHaveBeenCalledWith(4, 'c1', 'yes', 'en')
    expect(clarify).not.toHaveBeenCalled()
    expect(await screen.findByText('This would go to an expert')).toBeInTheDocument()
  })

  // An example is saved nowhere, so a language switch checks it again. The
  // check alone asks the question again: the farmer's answer, and the advice
  // it earned, must survive the switch.
  it('keeps the advice a Doubt Doctor answer earned when the language is switched', async () => {
    const asked = { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] }
    const advised = { problem_id: null, outcome: 'advise', resolved_target: 'rice_blast', advisory: result('advise').advisory }
    exampleAnswer.mockResolvedValue(advised)
    example.mockResolvedValue(ex('clarify', { clarify: { ...asked, question: 'क्या धब्बे तकली के आकार के हैं?' } }))
    show(ex('clarify', { clarify: asked }))
    await userEvent.click(await screen.findByRole('button', { name: 'Yes' }))
    expect(await screen.findByText(/spindle lesions/i)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'switch language' }))

    expect(await screen.findByText(/क्या धब्बे तकली के आकार के हैं\?/)).toBeInTheDocument()
    expect(example).toHaveBeenCalledWith(4, EXAMPLE.url, 'hi')
    expect(exampleAnswer).toHaveBeenLastCalledWith(4, 'c1', 'yes', 'hi')
    expect(screen.getByText(/spindle lesions/i)).toBeInTheDocument()
    // The question is not put back as though it was never answered.
    expect(screen.queryByRole('button', { name: /^(yes|हाँ)$/i })).not.toBeInTheDocument()
  })

  it('keeps an example sent to an expert by "can\'t tell" there when the language is switched', async () => {
    const asked = { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] }
    exampleAnswer.mockResolvedValueOnce({ problem_id: null, outcome: 'escalate', message: 'If this were a photo of your own field, an expert would look at it.' })
    exampleAnswer.mockResolvedValueOnce({ problem_id: null, outcome: 'escalate', message: 'अगर यह आपके अपने खेत की फोटो होती, तो विशेषज्ञ इसे देखते।' })
    example.mockResolvedValue(ex('clarify', { clarify: asked }))
    show(ex('clarify', { clarify: asked }))
    await userEvent.click(await screen.findByRole('button', { name: /can.t tell/i }))
    await screen.findByText(/an expert would look at it/)

    await userEvent.click(screen.getByRole('button', { name: 'switch language' }))

    expect(await screen.findByText('अगर यह आपके अपने खेत की फोटो होती, तो विशेषज्ञ इसे देखते।')).toBeInTheDocument()
    expect(exampleAnswer).toHaveBeenLastCalledWith(4, 'c1', 'unknown', 'hi')
  })

  it('shows a fresh check unanswered when it no longer asks the question that was answered', async () => {
    const asked = { cue_id: 'c1', question: 'Are the spots spindle-shaped?', candidates: [] }
    exampleAnswer.mockResolvedValue({ problem_id: null, outcome: 'advise', resolved_target: 'rice_blast', advisory: result('advise').advisory })
    example.mockResolvedValue(ex('escalate', { message: 'हिंदी संदेश' }))
    show(ex('clarify', { clarify: asked }))
    await userEvent.click(await screen.findByRole('button', { name: 'Yes' }))
    await screen.findByText(/spindle lesions/i)

    await userEvent.click(screen.getByRole('button', { name: 'switch language' }))

    expect(await screen.findByText('हिंदी संदेश')).toBeInTheDocument()
    expect(exampleAnswer).toHaveBeenCalledTimes(1)
  })
})

describe('a pesticide line no native speaker has checked', () => {
  const card = (inEnglish: boolean) => result('advise', {
    advisory: {
      target: 'rice_blast', name: 'Rice blast', signature: 'Spindle lesions with grey centres',
      what_to_check: 'Check the upper leaves of 10 plants.',
      what_to_avoid: ['Do not spray more nitrogen.'],
      ladder: [], expert_trigger: '', citations: [], icar_options: [], in_english: inEnglish,
    },
  } as Partial<DiagnoseResult>)

  it('says why the card shows it in English', async () => {
    show(card(true))
    expect(await screen.findByText('Do not spray more nitrogen.')).toBeInTheDocument()
    expect(screen.getByText(/in English until someone who speaks your language/i)).toBeInTheDocument()
  })

  it('says nothing when every line is in the farmer\'s language', async () => {
    show(card(false))
    expect(await screen.findByText('Do not spray more nitrogen.')).toBeInTheDocument()
    expect(screen.queryByText(/in English until someone who speaks your language/i)).not.toBeInTheDocument()
  })
})
