// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { reportUncaught, resetCrashReports } from './crashReport'

// React's boundary sees only what breaks while drawing. A tap handler, a timer
// or a promise that failed was known to nobody but the farmer.
const sent = vi.fn(async (_url: string, _init?: RequestInit) => new Response('{}', { status: 200 }))
reportUncaught()
const fail = (type: 'error' | 'unhandledrejection', what: unknown) =>
  window.dispatchEvent(Object.assign(new Event(type), type === 'error' ? { error: what } : { reason: what }))

beforeEach(() => { resetCrashReports(); sent.mockClear(); vi.stubGlobal('fetch', sent) })
afterEach(() => vi.unstubAllGlobals())

describe('a crash outside React', () => {
  it('is reported from a handler and from a promise', () => {
    fail('error', new TypeError('x is undefined'))
    fail('unhandledrejection', new Error('nobody caught this'))
    expect(sent).toHaveBeenCalledTimes(2)
    expect(String(sent.mock.calls[0][1]?.body)).toContain('x is undefined')
  })
  it('is not a cancelled request, a missing signal, or an answer the server refused', () => {
    fail('unhandledrejection', new DOMException('gone', 'AbortError'))
    fail('unhandledrejection', new TypeError('Failed to fetch'))
    fail('unhandledrejection', Object.assign(new Error('409'), { name: 'ApiError' }))
    expect(sent).not.toHaveBeenCalled()
  })
})
