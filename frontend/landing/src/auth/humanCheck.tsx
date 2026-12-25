// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useCallback, useRef, useState, type ReactNode } from 'react'
import Turnstile from './Turnstile'

/** The person check for a form that asks for codes, one token per request.
 *
 *  `box` goes above the send button. `spend()` hands over the current token
 *  for a request and asks the box for the next, so a Resend carries a fresh
 *  one. `waiting` is true while a box is on screen and has no token yet:
 *  the send and resend buttons wait on it, instead of sending a request the
 *  server can only refuse. */
export function useHumanCheck(lang?: string): {
  box: ReactNode; token: string | null; waiting: boolean; spend: () => string | null
} {
  const [token, setToken] = useState<string | null>(null)
  const [needed, setNeeded] = useState(false)
  const resetter = useRef<(() => void) | null>(null)
  const held = useRef<string | null>(null)
  const take = useCallback((t: string | null) => {
    held.current = t
    setToken(t)
  }, [])
  const spend = useCallback(() => {
    const t = held.current
    held.current = null
    setToken(null)
    resetter.current?.()
    return t
  }, [])
  const box = <Turnstile lang={lang} onToken={take} onNeeded={setNeeded} resetter={resetter} />
  return { box, token, waiting: needed && token === null, spend }
}
