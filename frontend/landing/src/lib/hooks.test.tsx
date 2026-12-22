import { act, render, screen } from '@testing-library/react'
import { api } from '../api/client'
import { clearCache, markStale, useAsync } from './hooks'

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

  it('is cancelled when the last screen waiting on it goes away', async () => {
    let signal: AbortSignal | undefined
    const fn = vi.fn((s: AbortSignal) => { signal = s; return new Promise<string>(() => undefined) })
    const a = render(<Reader fn={fn} id="a" />)
    const b = render(<Reader fn={fn} id="b" />)
    expect(fn).toHaveBeenCalledTimes(1)
    a.unmount()
    expect(signal?.aborted).toBe(false)                     // the other screen still wants it
    b.unmount()
    expect(signal?.aborted).toBe(true)
  })
})
