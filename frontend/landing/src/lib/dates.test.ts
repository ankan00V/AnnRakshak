import { isFutureDay, isoDay } from './dates'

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
