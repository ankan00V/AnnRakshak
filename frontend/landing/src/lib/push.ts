// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { api } from '../api/client'

export type PushState = 'unsupported' | 'blocked' | 'off' | 'on'

/** Which field this browser's notifications were turned on for. A push
 *  subscription belongs to the browser, not to whoever is signed in, so on a
 *  phone two farmers share it would go on showing the first farmer's alerts —
 *  their disease, their field — on the lock screen after they had logged out.
 *  Remembering the farm lets the next sign-in tell whose they are. */
const PUSH_FARM = 'ar.push.farm'

function rememberFarm(farmId: number | null) {
  try {
    if (farmId == null) localStorage.removeItem(PUSH_FARM)
    else localStorage.setItem(PUSH_FARM, String(farmId))
  } catch {
    /* private mode */
  }
}

/** The field this browser's notifications are for, if it has any. */
export function pushFarm(): number | null {
  try {
    const raw = localStorage.getItem(PUSH_FARM)
    return raw ? Number(raw) : null
  } catch {
    return null
  }
}

async function subscription(): Promise<PushSubscription | null> {
  if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return null
  const reg = await navigator.serviceWorker.getRegistration('/')
  return (await reg?.pushManager.getSubscription()) ?? null
}

/** This browser's push address, read on the phone without asking the server. */
export async function pushEndpoint(): Promise<string | null> {
  try {
    return (await subscription())?.endpoint ?? null
  } catch {
    return null
  }
}

/** Stop this browser receiving pushes, without the server: the push service
 *  then refuses the next send and the server drops its row (app/notify.py).
 *  Used when the account is leaving the phone and may no longer be able to
 *  ask the server itself. Never throws. */
export async function forgetPush(): Promise<void> {
  rememberFarm(null)
  try {
    await (await subscription())?.unsubscribe()
  } catch {
    /* nothing to undo, or the browser would not: either way nothing to say */
  }
}

export function pushSupported(): boolean {
  return window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
}

export async function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return null
  try {
    return await navigator.serviceWorker.register('/sw.js', { scope: '/' })
  } catch {
    return null
  }
}

function keyBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const pad = '='.repeat((4 - (b64url.length % 4)) % 4)
  const raw = atob((b64url + pad).replace(/-/g, '+').replace(/_/g, '/'))
  const out = new Uint8Array(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

/** Whether this phone's notifications reach this field.
 *
 *  The browser only knows that it holds a subscription, not which field the
 *  server sends it for; taken at its word, a field the phone never hears
 *  about said "on". So the server is asked. If it cannot be asked (offline),
 *  "off" is the honest answer: turning it on again is harmless. */
export async function pushState(farmId: number): Promise<PushState> {
  if (!pushSupported()) return 'unsupported'
  if (Notification.permission === 'denied') return 'blocked'
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  if (!sub) return 'off'
  const { on } = await api.pushStatus(farmId, sub.endpoint).catch(() => ({ on: false }))
  return on ? 'on' : 'off'
}

/** Ask permission, subscribe this browser, and register it for the farm. */
export async function enablePush(farmId: number): Promise<PushState> {
  if (!pushSupported()) return 'unsupported'
  const perm = await Notification.requestPermission()
  if (perm !== 'granted') return perm === 'denied' ? 'blocked' : 'off'
  const reg = (await registerWorker()) ?? (await navigator.serviceWorker.ready)
  const { public_key } = await api.pushKey()
  let sub = await reg.pushManager.getSubscription()
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(public_key) })
  await api.pushSubscribe(farmId, sub.toJSON())
  rememberFarm(farmId)
  return 'on'
}

export async function disablePush(): Promise<PushState> {
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  if (sub) {
    await api.pushUnsubscribe(sub.endpoint).catch(() => undefined)
    await sub.unsubscribe()
  }
  rememberFarm(null)
  return 'off'
}

/* An officer's browser. Not tied to a field: it hears when a case lands on
 * the officer's desk, moves to it, or is about to leave it (backend app/desk). */

export async function officerPushState(): Promise<PushState> {
  if (!pushSupported()) return 'unsupported'
  if (Notification.permission === 'denied') return 'blocked'
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  if (!sub) return 'off'
  const { on } = await api.officerPushStatus(sub.endpoint).catch(() => ({ on: false }))
  return on ? 'on' : 'off'
}

export async function enableOfficerPush(): Promise<PushState> {
  if (!pushSupported()) return 'unsupported'
  const perm = await Notification.requestPermission()
  if (perm !== 'granted') return perm === 'denied' ? 'blocked' : 'off'
  const reg = (await registerWorker()) ?? (await navigator.serviceWorker.ready)
  const { public_key } = await api.pushKey()
  let sub = await reg.pushManager.getSubscription()
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(public_key) })
  await api.officerPushSubscribe(sub.toJSON())
  return 'on'
}

/** Off for this officer only. The browser's subscription itself is kept: on
 *  a phone that is also a farmer's, it may still be carrying their fields. */
export async function disableOfficerPush(): Promise<PushState> {
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  if (sub) await api.officerPushUnsubscribe(sub.toJSON()).catch(() => undefined)
  return 'off'
}
