// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, screen } from '@testing-library/react'
import { api } from '../api/client'
import { useState } from 'react'
import { clearCache, LINGER_MS, markStale, useAsync } from './hooks'

// Six farmer screens open on /home. On 2G every tab tap asked for it again
// while the answer already on screen was seconds old, two screens mounted
// together asked twice, and a screen left mid-request kept downloading.

function Reader({ fn, freshMs, id = 'r' }: { fn: (s: AbortSignal) => Promise<string>; freshMs?: number; id?: string }) {
  const q = useAsync(fn, [], 'home:7:mr', { freshMs })
  return (
    <p>
      <span data-testid={id}>{q.data ?? '…'}</span>
      <button onClick={q.reload}>reload-{id}</button>
    </p>
  )
}

beforeEach(() => clearCache())

describe('the home request', () => {
  it('is asked once for two screens that open together', async () => {
    const fn = vi.fn(async () => 'home')
    render(<><Reader fn={fn} id="a" /><Reader fn={fn} id="b" /></>)
    expect(await screen.findByText('home', { selector: '[data-testid=a]' })).toBeInTheDocument()
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('is not asked again within its freshness window, unless something was written', async () => {
    const fn = vi.fn(async () => 'home')
    const first = render(<Reader fn={fn} freshMs={60_000} />)
    await screen.findByText('home')
    first.unmount()

    const again = render(<Reader fn={fn} freshMs={60_000} />)
    expect(screen.getByText('home')).toBeInTheDocument()   // shown at once, from memory
    expect(fn).toHaveBeenCalledTimes(1)
    again.unmount()

    markStale()                                             // a photo was sent, an answer saved
    render(<Reader fn={fn} freshMs={60_000} />)
    await vi.waitFor(() => expect(fn).toHaveBeenCalledTimes(2))
  })

  it('does not trust an answer that left before a write and landed after it', async () => {
    let land: (v: string) => void = () => undefined
    const fn = vi.fn(() => new Promise<string>((r) => { land = r }))
    const first = render(<Reader fn={fn} freshMs={60_000} />)
    await new Promise((r) => setTimeout(r, 5))
    markStale()                                             // the photo is saved while /home is on its way
    await act(async () => land('without the photo'))
    first.unmount()

    render(<Reader fn={fn} freshMs={60_000} />)
    await vi.waitFor(() => expect(fn).toHaveBeenCalledTimes(2))
  })

  it('is asked again after any write the app makes', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"alert_id":1,"outcome":"found"}', { status: 200 })))
    try {
      const fn = vi.fn(async () => 'home')
      const first = render(<Reader fn={fn} freshMs={60_000} />)
      await screen.findByText('home')
      first.unmount()
      await api.alertOutcome(1, 'found', 'en')
      render(<Reader fn={fn} freshMs={60_000} />)
      await vi.waitFor(() => expect(fn).toHaveBeenCalledTimes(2))
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('always asks on reload, window or not', async () => {
    const fn = vi.fn(async () => 'home')
    render(<Reader fn={fn} freshMs={60_000} />)
    await screen.findByText('home')
    await act(async () => screen.getByText('reload-r').click())
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('is cancelled when the last screen waiting on it has been gone a while', () => {
    vi.useFakeTimers()
    try {
      let signal: AbortSignal | undefined
      const fn = vi.fn((s: AbortSignal) => { signal = s; return new Promise<string>(() => undefined) })
      const a = render(<Reader fn={fn} id="a" />)
      const b = render(<Reader fn={fn} id="b" />)
      expect(fn).toHaveBeenCalledTimes(1)
      a.unmount()
      expect(signal?.aborted).toBe(false)                   // the other screen still wants it
      b.unmount()
      expect(signal?.aborted).toBe(false)                   // the next screen may want it too
      vi.advanceTimersByTime(LINGER_MS)
      expect(signal?.aborted).toBe(true)                    // nobody came back for it
    } finally {
      vi.useRealTimers()
    }
  })

  it('carries over to the next tab, which gets the same answer without asking again', async () => {
    // Home to Alerts: React unmounts Home before it mounts Alerts, so for a
    // moment nobody is waiting on /home. That moment must not cost the
    // half-downloaded answer.
    let answer!: (v: string) => void
    let signal: AbortSignal | undefined
    const fn = vi.fn((s: AbortSignal) => {
      signal = s
      return new Promise<string>((r) => { answer = r })
    })
    function Tabs() {
      const [tab, setTab] = useState<'home' | 'alerts'>('home')
      return (
        <>
          <button onClick={() => setTab('alerts')}>alerts tab</button>
          {tab === 'home' ? <Reader key="home" fn={fn} id="home" /> : <Reader key="alerts" fn={fn} id="alerts" />}
        </>
      )
    }
    render(<Tabs />)
    act(() => screen.getByText('alerts tab').click())
    expect(screen.queryByTestId('home')).toBeNull()
    expect(signal?.aborted).toBe(false)
    await act(async () => answer('the morning'))
    expect(screen.getByTestId('alerts')).toHaveTextContent('the morning')
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('a screen that comes back before the request is cancelled joins it', () => {
    vi.useFakeTimers()
    try {
      let signal: AbortSignal | undefined
      const fn = vi.fn((s: AbortSignal) => { signal = s; return new Promise<string>(() => undefined) })
      render(<Reader fn={fn} id="a" />).unmount()
      vi.advanceTimersByTime(LINGER_MS - 1)
      render(<Reader fn={fn} id="b" />)
      vi.advanceTimersByTime(LINGER_MS)
      expect(fn).toHaveBeenCalledTimes(1)
      expect(signal?.aborted).toBe(false)                   // the screen back on it still wants it
    } finally {
      vi.useRealTimers()
    }
  })
})

// A visitor's first "who am I?" comes back 401 and clears the cache, which
// ends whatever session there was. A screen that is still up — the sign-up
// form, asking how codes are sent and which person check to show — must get
// its answer all the same, not lose it to a session it never belonged to.
describe('a session that ends while a screen is still up', () => {
  function Unnamed({ fn }: { fn: (s: AbortSignal) => Promise<string> }) {
    const q = useAsync(fn, [])
    return <span data-testid="u">{q.error ? `error: ${q.error.message}` : q.data ?? '…'}</span>
  }

  it('asks an unnamed request again, and shows its answer', async () => {
    const answers: ((v: string) => void)[] = []
    const fn = vi.fn(() => new Promise<string>((res) => { answers.push(res) }))
    render(<Unnamed fn={fn} />)
    act(() => clearCache())
    expect(fn).toHaveBeenCalledTimes(2)
    await act(async () => { answers.forEach((res) => res('sms codes')) })
    expect(screen.getByTestId('u')).toHaveTextContent('sms codes')
  })

  it('asks a named request again rather than leaving it cancelled', async () => {
    const signals: AbortSignal[] = []
    const fn = vi.fn((s: AbortSignal) => {
      signals.push(s)
      return new Promise<string>((res, rej) => {
        s.addEventListener('abort', () => rej(new Error('aborted')))
        if (signals.length > 1) res('the sitekey')
      })
    })
    render(<Reader fn={fn} id="k" />)
    await act(async () => clearCache())
    expect(signals[0].aborted).toBe(true)
    expect(fn).toHaveBeenCalledTimes(2)
    expect(await screen.findByText('the sitekey')).toBeInTheDocument()
  })

  it('does not keep the ended session\'s answer on screen while it asks again', async () => {
    let call = 0
    let second: (v: string) => void = () => undefined
    const fn = vi.fn(() => (++call === 1 ? Promise.resolve('asha\'s field') : new Promise<string>((res) => { second = res })))
    render(<Unnamed fn={fn} />)
    expect(await screen.findByText('asha\'s field')).toBeInTheDocument()
    act(() => clearCache())
    expect(screen.getByTestId('u')).toHaveTextContent('…')
    await act(async () => second('nobody\'s'))
    expect(screen.getByTestId('u')).toHaveTextContent('nobody\'s')
  })
})
