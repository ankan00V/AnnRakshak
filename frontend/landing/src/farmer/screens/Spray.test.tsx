// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Farm, Home, LabelVerdict, WeatherView } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import Spray from './Spray'

// "Veto, never endorse" is the rule this screen exists to keep: the spray
// check has no vocabulary for "safe", and a refusal must never be dressed as
// an answer the farmer can act on.
const labelCheck = vi.fn()
const labelNote = vi.fn()
const logSpray = vi.fn()
// Which field is being looked at. `read_only` is what marks the shared
// demonstration data, and it is the whole difference between a verdict that
// is about somebody's crop and one that is about nobody's.
let farmRows: Partial<Farm>[] = [{ id: 7, read_only: false }]
// The field's home screen: its crop, and the problems diagnosed on it.
let homeData: unknown = { problems: [] }
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      // Only the parts this screen reads; the rest of these shapes is not
      // what the spray check is about.
      farms: async () => farmRows as Farm[],
      home: async () => homeData as unknown as Home,
      targets: async () => [
        { id: 'rice_blast', crop: 'rice', kind: 'disease', tier: 'diagnosable', name: 'Rice blast', signature: '' },
        { id: 'rice_false_smut', crop: 'rice', kind: 'disease', tier: 'diagnosable', name: 'False smut', signature: '' },
        { id: 'rice_healthy', crop: 'rice', kind: 'healthy', tier: 'diagnosable', name: 'Healthy rice', signature: '' },
      ],
      weather: async () => ({
        spray: { now: null, windows: [], reasons_text: null },
      }) as unknown as WeatherView,
      labelCheck: (...a: unknown[]) => labelCheck(...a),
      labelNote: (...a: unknown[]) => labelNote(...a),
      logSpray: (...a: unknown[]) => logSpray(...a),
    },
  }
})

const verdict = (over: Partial<LabelVerdict>): LabelVerdict => ({
  code: 'x', message: 'A sentence about this product.', ingredient: null, product: 'Mancozeb',
  is_veto: false, tone: 'ok', target: null, ...over,
})

function screenUnderTest() {
  localStorage.setItem('ar.farm', '7')
  return render(
    <MemoryRouter>
      <FarmerProvider><Spray /></FarmerProvider>
    </MemoryRouter>,
  )
}

async function check(product = 'Mancozeb') {
  const box = await screen.findByRole('textbox')
  await userEvent.type(box, product)
  await userEvent.keyboard('{Enter}')
}

beforeEach(() => {
  labelCheck.mockReset()
  labelNote.mockReset()
  logSpray.mockReset()
  farmRows = [{ id: 7, read_only: false }]
  // The farm list is shared through the request cache, so without this a
  // later test reads the field the previous one was looking at.
  clearCache()
})

describe('the spray check', () => {
  it('never offers to log a spray it just vetoed', async () => {
    // The button says "I am spraying now". Offering it under a refusal would
    // turn a veto into a step on the way to spraying anyway.
    labelCheck.mockResolvedValue(verdict({ tone: 'stop', is_veto: true, message: 'Do not spray this.' }))
    screenUnderTest()
    await check()

    expect(await screen.findByText('Do not spray this.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /spraying now/i })).not.toBeInTheDocument()
    expect(logSpray).not.toHaveBeenCalled()
  })

  it('shows a veto straight away, without waiting on the AI note', async () => {
    // Only an unrecognised product waits for the note. A refusal that waited
    // would leave a farmer holding a sprayer and looking at a spinner.
    labelCheck.mockResolvedValue(verdict({ tone: 'stop', is_veto: true, message: 'Do not spray this.' }))
    labelNote.mockReturnValue(new Promise(() => {})) // never answers
    screenUnderTest()
    await check()

    expect(await screen.findByText('Do not spray this.')).toBeInTheDocument()
  })

  it('offers the spray log only when nothing was found against the product', async () => {
    labelCheck.mockResolvedValue(verdict({ tone: 'ok', is_veto: false, message: 'No objection found in our records.' }))
    screenUnderTest()
    await check()

    expect(await screen.findByText('No objection found in our records.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /spraying now/i })).toBeInTheDocument()
  })

  it('does not dress "no objection" as an approval', async () => {
    // The green shield-tick is "all clear" on Home and Alerts; under a spray
    // verdict a farmer at the counter reads it as "approved".
    labelCheck.mockResolvedValue(verdict({ tone: 'ok', is_veto: false, message: 'No objection found in our records.' }))
    screenUnderTest()
    await check()

    const card = (await screen.findByText('No objection found in our records.')).closest('section')!
    expect(card.querySelector('.lucide-shield-check')).toBeNull()
    expect(card.textContent).toMatch(/not a safety approval/i)
  })

  it('shows the card\'s own warning for a registered product it warns about', async () => {
    labelCheck.mockResolvedValue(verdict({
      tone: 'caution', is_veto: false, title: 'Read this warning first',
      message: 'Our records list this product for this crop and problem, but our advice for it warns: Do not spray pyrethroids or repeat neonicotinoids — whitefly resurges after both.',
    }))
    screenUnderTest()
    await check('Imidacloprid')

    expect(await screen.findByRole('heading', { name: 'Read this warning first' })).toBeInTheDocument()
    const card = screen.getByText(/whitefly resurges/).closest('section')!
    expect(card.querySelector('.lucide-triangle-alert, .lucide-alert-triangle')).not.toBeNull()
    expect(card.textContent).toMatch(/not a safety approval/i)
  })

  it('does not send a farmer to a printed label for a recipe made at home', async () => {
    // Neem seed kernel extract is made in a bucket: the card's recipe is its
    // dose, and there is no label to read.
    labelCheck.mockResolvedValue(verdict({
      code: 'HOMEMADE_LISTED', tone: 'ok', is_veto: false, homemade: 'nske_5', product: 'Neem seed kernel extract',
      message: 'The advice card lists this home preparation. Use the recipe and strength on the card.',
    }))
    screenUnderTest()
    await check('NSKE')

    const card = (await screen.findByText(/Use the recipe and strength/)).closest('section')!
    expect(card.textContent).toMatch(/not a safety approval/i)
    expect(card.textContent).toMatch(/make it as the card says/i)
    expect(card.textContent).not.toMatch(/printed label/i)
  })

  it('does not call an unrecognised product safe', async () => {
    // 'unknown' means no record, which is not approval. Nothing on the card
    // may read as one.
    labelCheck.mockResolvedValue(verdict({
      tone: 'unknown', is_veto: false, note_available: false,
      message: 'I do not have a record of this product. Ask an expert before using it.',
    }))
    screenUnderTest()
    await check('Something made up')

    const message = await screen.findByText(/do not have a record/i)
    // The screen's own footnote says the app never calls a pesticide safe, so
    // the check is on the verdict card, not the page.
    const card = message.closest('section')
    expect(card).not.toBeNull()
    expect(card!.textContent).not.toMatch(/\bsafe\b/i)
  })
})

describe('the spray check on the demonstration field', () => {
  // Every answer this screen gives is about one field: whether the product
  // suits that crop, against that diagnosis, at a dose for that plot. The
  // demonstration field is shared by everyone trying the app and has none of
  // those, so a verdict here would be a guess in the clothes of advice — on
  // the one screen where being wrong is bought at the counter and sprayed.
  it('asks for a real field instead of taking a product', async () => {
    farmRows = [{ id: 7, read_only: true }]
    screenUnderTest()

    expect(await screen.findByText(/demonstration field/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /add your own field/i }))
      .toHaveAttribute('href', '/signup/farmer')
    // The box is the whole screen; leaving it would be leaving the feature on.
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('never reaches the label check from the demonstration field', async () => {
    farmRows = [{ id: 7, read_only: true }]
    screenUnderTest()
    await screen.findByText(/demonstration field/i)

    expect(labelCheck).not.toHaveBeenCalled()
  })

  it('still works on a field of your own', async () => {
    // The gate must be the demonstration field, not every field.
    labelCheck.mockResolvedValue(verdict({ tone: 'ok', message: 'No objection found in our records.' }))
    screenUnderTest()
    await check()

    expect(await screen.findByText('No objection found in our records.')).toBeInTheDocument()
    expect(screen.queryByText(/demonstration field/i)).not.toBeInTheDocument()
  })
})

describe('what the product is checked against', () => {
  beforeEach(() => {
    farmRows = [{ id: 7, read_only: false }]
    homeData = {
      farm: { crop: 'rice' },
      problems: [{ id: 3, target: 'rice_false_smut', name: 'False smut', status: 'open', image_url: null }],
    }
  })
  afterEach(() => { homeData = { problems: [] } })

  it('starts on the latest diagnosis, and checks against another problem when the farmer picks it', async () => {
    labelCheck.mockResolvedValue(verdict({}))
    screenUnderTest()
    const pick = await screen.findByRole('combobox')
    expect(await screen.findByRole('option', { name: /False smut \(latest diagnosis\)/ })).toBeInTheDocument()
    expect((pick as HTMLSelectElement).value).toBe('rice_false_smut')
    expect(screen.queryByRole('option', { name: /Healthy rice/ })).toBeNull()  // a healthy plant is not a problem to spray for
    await check()
    expect(labelCheck).toHaveBeenLastCalledWith(7, 'Mancozeb', 'en', 'rice_false_smut')
    // another problem: the product on screen is checked again against it
    await userEvent.selectOptions(pick, 'rice_blast')
    expect(labelCheck).toHaveBeenLastCalledWith(7, 'Mancozeb', 'en', 'rice_blast')
    await userEvent.selectOptions(pick, 'none')
    expect(labelCheck).toHaveBeenLastCalledWith(7, 'Mancozeb', 'en', 'none')
  })
})

describe('the common bottles in the farmer\'s own script', () => {
  it('names them in Marathi, with the label\'s spelling under, and checks the label\'s name', async () => {
    localStorage.setItem('ar.lang.v2', JSON.stringify('mr'))
    labelCheck.mockResolvedValue(verdict({}))
    screenUnderTest()
    const chip = await screen.findByRole('button', { name: /मॅन्कोझेब/ })
    expect(chip).toHaveTextContent('Mancozeb')
    await userEvent.click(chip)
    expect(labelCheck).toHaveBeenCalledWith(7, 'Mancozeb', 'mr', expect.anything())
  })
})

