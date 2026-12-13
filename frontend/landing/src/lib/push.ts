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

export async function pushState(): Promise<PushState> {
  if (!pushSupported()) return 'unsupported'
  if (Notification.permission === 'denied') return 'blocked'
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  return sub ? 'on' : 'off'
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
