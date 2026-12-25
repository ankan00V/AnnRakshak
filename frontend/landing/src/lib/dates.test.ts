// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { isFutureDay, isoDay, serverTime } from './dates'

describe('days on the phone\'s own calendar', () => {
  afterEach(() => vi.useRealTimers())

  it('is still today in India before 05:30, when UTC is yesterday', () => {
    vi.useFakeTimers()
    // 01:00 on 22 Dec in India is 19:30 on 21 Dec in UTC.
    vi.setSystemTime(new Date(2026, 11, 22, 1, 0))
    expect(isoDay()).toBe('2026-12-22')
    expect(isFutureDay('2026-12-22')).toBe(false)
    expect(isFutureDay('2026-12-23')).toBe(true)
  })
})

describe('a moment the server wrote', () => {
  // The server keeps India's clock. Read as UTC, an evening photo was dated
  // tomorrow and the fourteen healthy days ran five and a half hours long.
  it('is India time, whatever zone the phone is set to', () => {
    expect(serverTime('2026-12-24T19:00:00').toISOString()).toBe('2026-12-24T13:30:00.000Z')
    expect(serverTime('2026-12-24T19:00:00').toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric' })).toBe('24')
  })
  it('is left alone when it names its zone', () => {
    expect(serverTime('2026-12-24T19:00:00Z').toISOString()).toBe('2026-12-24T19:00:00.000Z')
  })
})
