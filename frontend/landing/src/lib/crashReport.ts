// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Tell the server a screen crashed (backend/app/routers/client_errors.py).
 *
 *  Before this the only record of a crash was the console of a phone in a
 *  field. What is sent is what a developer needs and nothing about the
 *  farmer: the error, where in the code, the shape of the route (no query,
 *  numbers blotted out), the language and which build. The server scrubs it
 *  again, since anyone can post to it. */
import { savedLang } from './i18n'

const MAX_PER_PAGE = 5
let sent = 0
const seen = new Set<string>()

const LONG_NUMBER = /\d[\d\s-]{4,}\d/g

function clean(text: string | null | undefined, cap: number): string {
  return (text ?? '').replace(LONG_NUMBER, '[number]').slice(0, cap)
}

/** The hashed name of the entry script says which build this is. */
function build(): string {
  const src = document.querySelector('script[type="module"][src]')?.getAttribute('src') ?? ''
  return src.split('/').pop()?.slice(0, 64) ?? ''
}

/** For tests. */
export function resetCrashReports() {
  sent = 0
  seen.clear()
}

/** A tap handler, a timer or a promise that fails never reaches React's error
 *  boundary, so those are listened for here. A request the page itself
 *  cancelled, or one with no signal to send it, is not a crash. */
export function reportUncaught(target: Window = window): void {
  const ours = (e: unknown) => e instanceof Error && e.name !== 'AbortError' && e.name !== 'ApiError'
    && !/failed to fetch|load failed|networkerror/i.test(e.message)
  target.addEventListener('error', (ev) => { if (ours(ev.error)) reportCrash(ev.error) })
  target.addEventListener('unhandledrejection', (ev) => { if (ours(ev.reason)) reportCrash(ev.reason) })
}

export function reportCrash(error: unknown, componentStack?: string | null): void {
  try {
    const e = error instanceof Error ? error : new Error(String(error))
    const message = clean(`${e.name}: ${e.message}`, 2000)
    // One report for a crash repeated over and over, and only a few in all: a
    // screen that crashes in a loop must not become a loop of requests.
    const route = location.pathname.replace(/\/\d+(?=\/|$)/g, '/:id').slice(0, 500)
    const key = `${route} ${message}`
    if (sent >= MAX_PER_PAGE || seen.has(key)) return
    seen.add(key)
    sent += 1
    void fetch('/api/client-errors', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'omit',
      keepalive: true,
      body: JSON.stringify({
        message,
        stack: clean(e.stack, 8000),
        component_stack: clean(componentStack, 8000),
        route,
        build: build(),
        lang: savedLang(),
      }),
    }).catch(() => undefined)
  } catch {
    /* reporting a crash must never be the next crash */
  }
}
