// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Me } from '../api/types'
import { clearCache, useAsync } from '../lib/hooks'
import { inMemory, pendingPhotos, queuePhoto, setStore } from '../lib/outbox'
import { AuthProvider, forgetAccountHere, useAuth } from './AuthContext'
import { noteTrusted, wasTrusted } from './trusted'

// What a shared phone keeps of a farmer outside the screen: the push
// subscription on the lock screen, the photographs waiting for signal, and the
// answers saved for the next offline morning. None of it may stay for the
// next person.

const me = vi.fn()
const logout = vi.fn()
vi.mock('../api/client', async (orig) => {
  const real = await orig<typeof import('../api/client')>()
  return { ...real, api: { ...real.api, me: () => me(), logout: (endpoint?: string | null) => logout(endpoint) } }
})

const push = { endpoint: null as string | null, farm: null as number | null, forgot: 0 }
vi.mock('../lib/push', () => ({
  pushEndpoint: async () => push.endpoint,
  pushFarm: () => push.farm,
  forgetPush: async () => { push.forgot += 1; push.farm = null },
}))

const FARMER: Me = {
  id: 1, role: 'farmer', name: 'Sunita Bhoyar', phone: '+919876543210',
  email: 'sunita@example.in', lang: 'mr', is_demo: false, farm_ids: [7],
  profile: { district: 'Bhandara', village: 'Mohadi' },
}

function Buttons({ who }: { who: Me }) {
  const { logout: signOut, signIn } = useAuth()
  return (
    <>
      <button onClick={() => { void signOut() }}>Log out</button>
      <button onClick={() => signIn(who)}>Sign in</button>
    </>
  )
}

function app(who: Me = FARMER) {
  return render(<MemoryRouter><AuthProvider><Buttons who={who} /></AuthProvider></MemoryRouter>)
}

const photo = () => new Blob([new Uint8Array([0xff, 0xd8])], { type: 'image/jpeg' })

beforeEach(() => {
  me.mockReset().mockResolvedValue(FARMER)
  logout.mockReset().mockResolvedValue(undefined)
  Object.assign(push, { endpoint: null, farm: null, forgot: 0 })
  setStore(inMemory())
  localStorage.clear()
})

describe('logging out of a shared phone', () => {
  it('hands the push address to the log-out and stops the browser listening', async () => {
    push.endpoint = 'https://fcm.googleapis.com/fcm/send/this-phone'
    push.farm = 7
    app()
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    await waitFor(() => expect(logout).toHaveBeenCalledWith('https://fcm.googleapis.com/fcm/send/this-phone'))
    expect(push.forgot).toBe(1)
  })

  it('leaves no photograph of the field waiting to be sent', async () => {
    await queuePhoto(7, photo(), 'mr')
    app()
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    await waitFor(async () => expect(await pendingPhotos()).toHaveLength(0))
  })
})

describe('one tap on this phone', () => {
  it('ends when its owner signs out', async () => {
    noteTrusted('farmer')
    app()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    expect(wasTrusted('farmer')).toBe(false)
  })

  it('is still theirs after somebody looks round the demo', async () => {
    noteTrusted('farmer')
    app({ ...FARMER, id: 9, is_demo: true })
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    expect(wasTrusted('farmer')).toBe(true)
  })
})

describe('an account that has just been erased', () => {
  it('leaves nothing of itself on the phone', async () => {
    await queuePhoto(7, photo(), 'mr')
    localStorage.setItem('ar.farm', '7')
    noteTrusted('farmer')
    await forgetAccountHere()
    expect(wasTrusted('farmer')).toBe(false)
    expect(await pendingPhotos()).toHaveLength(0)
    expect(localStorage.getItem('ar.farm')).toBeNull()
    expect(push.forgot).toBe(1)
  })
})

describe('someone else signing in on the same phone', () => {
  it("drops the last farmer's waiting photos and notifications, and keeps their own", async () => {
    const NEXT: Me = { ...FARMER, id: 2, name: 'Ramesh', farm_ids: [9] }
    await queuePhoto(7, photo(), 'mr')     // the farmer before, whose session ran out
    await queuePhoto(9, photo(), 'mr')     // this farmer's own, from yesterday
    push.farm = 7
    app(NEXT)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(async () => expect((await pendingPhotos()).map((q) => q.farmId)).toEqual([9]))
    expect(push.forgot).toBe(1)
  })

  it('keeps the notifications when it is the same farmer back again', async () => {
    push.farm = 7
    app(FARMER)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(push.forgot).toBe(0)
  })

  it('drops notifications a browser turned on before it remembered whose field they were for', async () => {
    // Subscribed before the farm was kept beside it, then the session ran
    // out: nothing says these alerts are the next farmer's.
    push.endpoint = 'https://fcm.googleapis.com/fcm/send/this-phone'
    push.farm = null
    app({ ...FARMER, id: 2, name: 'Ramesh', farm_ids: [9] })
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(push.forgot).toBe(1))
  })

  it('has nothing to drop on a browser that never turned notifications on', async () => {
    app(FARMER)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await act(async () => { await Promise.resolve() })
    expect(push.forgot).toBe(0)
  })
})

describe('an answer that arrives after the log-out', () => {
  it('is not written back onto the phone for the next person', async () => {
    let answer: (v: { field: string }) => void = () => {}
    const slow = new Promise<{ field: string }>((resolve) => { answer = resolve })
    // The screen asks again for whoever comes next, and that is another
    // question: only the first one is answered with Sunita's field.
    const ask = vi.fn(() => new Promise<{ field: string }>(() => {})).mockReturnValueOnce(slow)
    renderHook(() => useAsync(ask, [], 'home:7:mr'))
    // Into the next millisecond, so the two requests never share a time stamp.
    await new Promise((r) => setTimeout(r, 5))
    act(() => clearCache())                          // the log-out, while /home is still on its way
    expect(ask).toHaveBeenCalledTimes(2)
    await act(async () => { answer({ field: "Sunita's paddy" }) })
    expect(Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i)!).filter((k) => k.startsWith('ar.last.v1:'))).toEqual([])
  })
})
