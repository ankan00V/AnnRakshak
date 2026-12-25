// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Summary } from '../api/types'
import { clearCache } from '../lib/hooks'
import OfficerShell from './OfficerShell'
import { OfficerLoadPanel } from './panels'

// The shared demo officer holds a supervisor's rank, so that a visitor sees a
// supervisor's console. The buttons that write across the district are not
// part of seeing it: the server refuses each, and a refusal reads as a fault.

let demo = false

vi.mock('../auth/AuthContext', () => ({
  useAuth: () => ({ me: { id: 1, name: 'Dr. Kale', is_demo: demo, profile: { supervisor: true, states: [] } } }),
}))
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return {
    ...real,
    api: {
      ...real.api,
      workload: async () => ({ officers: [], unassigned: 3, open_total: 3, older_reads: 2 }),
      worklist: async () => ({}),
      caseCounts: async () => ({ open: 3 }),
      summary: async () => ({ includes_demo_data: false }) as unknown as Summary,
    },
  }
})

beforeEach(() => clearCache())

describe('buttons that write across the district', () => {
  it('are a real supervisor\'s to press', async () => {
    demo = false
    render(<MemoryRouter><OfficerLoadPanel /><OfficerShell /></MemoryRouter>)
    expect(await screen.findByRole('button', { name: /route 3/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /run risk sweep/i })).toBeInTheDocument()
  })

  it('are not offered to the shared demo officer, who still reads the counts', async () => {
    demo = true
    render(<MemoryRouter><OfficerLoadPanel /><OfficerShell /></MemoryRouter>)
    expect(await screen.findByText(/3 .*waiting/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /route|read .*again|re-?read/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /run risk sweep/i })).not.toBeInTheDocument()
  })
})

describe('an officer\'s own data', () => {
  const menu = async (asDemo: boolean) => {
    demo = asDemo
    render(<MemoryRouter><OfficerShell /></MemoryRouter>)
    await userEvent.click(await screen.findByRole('button', { name: 'Dr. Kale' }))
  }

  it('can be downloaded and erased, saying which official acts stay', async () => {
    await menu(false)
    expect(screen.getByRole('link', { name: /download everything/i })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /delete my account/i }))
    expect(screen.getByText(/open cases on your desk go back to the district queue/i)).toBeInTheDocument()
  })

  it('is not the demo officer\'s to erase', async () => {
    await menu(true)
    expect(screen.queryByRole('button', { name: /delete my account/i })).not.toBeInTheDocument()
  })
})
