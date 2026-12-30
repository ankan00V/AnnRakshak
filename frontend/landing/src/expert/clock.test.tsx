// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen } from '@testing-library/react'
import type { CaseBrief } from '../api/types'
import { useNow } from '../lib/hooks'
import { makeT } from '../lib/i18n'
import { fill, type OT } from '../officer/lang'
import { RespondBy } from './ExpertConsole'

// "12 min left", "late", "waiting 26 h": numbers about time, on screens an
// officer can leave open all morning. They were read from the clock once, while
// drawing, and then froze until something else redrew the row — so a quiet
// queue showed a case past its time as still on time.

beforeEach(() => { vi.useFakeTimers({ now: new Date('2026-12-22T09:00:00Z') }) })
afterEach(() => { vi.useRealTimers() })

const en = makeT('en')
const t: OT = (key, vars) => fill(en(key), vars)

const brief = (respondBy: string) =>
  ({ id: 1, status: 'open', respond_by: respondBy, handovers: 0 }) as unknown as CaseBrief

it('counts a case down and says it is moving on when its time is up, with nothing else happening', () => {
  render(<RespondBy c={brief('2026-12-22T09:01:30Z')} t={t} />)
  expect(screen.getByText('2 min left')).toBeInTheDocument()
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(screen.getByText('1 min left')).toBeInTheDocument()
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(screen.getByText('moving on')).toBeInTheDocument()
})

it('gives every reader the same instant from one clock', () => {
  const seen: number[] = []
  function Reader() {
    const now = useNow(1000)
    seen.push(now)
    return <span>{now}</span>
  }
  const setInterval = vi.spyOn(window, 'setInterval')
  const { unmount } = render(<><Reader /><Reader /><Reader /></>)
  expect(setInterval).toHaveBeenCalledTimes(1)
  act(() => { vi.advanceTimersByTime(1000) })
  const last = seen.slice(-3)
  expect(new Set(last).size).toBe(1)
  expect(last[0]).toBe(Date.parse('2026-12-22T09:00:01Z'))
  const clear = vi.spyOn(window, 'clearInterval')
  unmount()
  expect(clear).toHaveBeenCalledTimes(1)       // the clock stops with its last reader
})
