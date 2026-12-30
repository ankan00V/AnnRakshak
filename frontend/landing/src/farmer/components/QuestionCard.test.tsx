// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '../../api/client'
import type { Farm, FarmerQuestion } from '../../api/types'
import { clearCache } from '../../lib/hooks'
import { FarmerProvider } from '../FarmerContext'
import QuestionCard from './QuestionCard'

const answer = vi.fn()
const seen = vi.fn()
let readOnly = false
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return { ...real, api: { ...real.api, farms: async () => [{ id: 7, read_only: readOnly }] as Farm[],
    answerQuestion: (...a: unknown[]) => answer(...a), questionSeen: async (...a: unknown[]) => seen(...a) } }
})

const Q = { id: 4, problem_id: 9, kind: 'choice', question: 'Have you sprayed anything?', asked_by: 'Dr. Kale', wants_words: false,
  choices: [{ key: 'yes', text: 'Yes' }, { key: 'no', text: 'No' }] } as unknown as FarmerQuestion

function show(over: Partial<FarmerQuestion> = {}, done = vi.fn()) {
  localStorage.setItem('ar.farm', '7')
  render(<MemoryRouter><FarmerProvider><QuestionCard q={{ ...Q, ...over }} onDone={done} /></FarmerProvider></MemoryRouter>)
  return done
}

beforeEach(() => {
  answer.mockReset().mockResolvedValue({})
  seen.mockReset()
  readOnly = false
  clearCache()
})

describe('a question from the officer', () => {
  it('is answered with one press, and leaves', async () => {
    const done = show()
    expect(screen.getByText('Dr. Kale asks')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'No' }))
    expect(answer).toHaveBeenCalledWith(9, 4, 'en', { answer: 'no' })
    expect(await screen.findByText('Sent to the officer.')).toBeInTheDocument()
    await waitFor(() => expect(done).toHaveBeenCalledOnce(), { timeout: 3000 })
  })

  it('is known to have been opened, wherever it is read', async () => {
    show()
    await waitFor(() => expect(seen).toHaveBeenCalledWith(9, 4))
  })

  it('asks which one after "yes", and still sends when the name is not known', async () => {
    show({ wants_words: true })
    await userEvent.click(await screen.findByRole('button', { name: 'Yes' }))
    expect(answer).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(answer).toHaveBeenCalledWith(9, 4, 'en', { answer: 'yes', text: undefined })
  })

  it('says when the officer no longer needs it, instead of "did not save"', async () => {
    answer.mockRejectedValue(new ApiError(409, 'closed'))
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'No' }))
    expect(await screen.findByText('The officer no longer needs this answer.')).toBeInTheDocument()
  })

  it('keeps the buttons when it really did not send', async () => {
    answer.mockRejectedValue(new ApiError(0, 'offline'))
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'No' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'No' })).toBeEnabled()
  })

  it('cannot be answered on a shared demo field', async () => {
    readOnly = true
    show()
    await waitFor(() => expect(screen.queryByRole('button', { name: 'No' })).not.toBeInTheDocument())
  })
})
