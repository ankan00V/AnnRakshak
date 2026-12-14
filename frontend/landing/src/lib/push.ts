import { api } from '../api/client'

export type PushState = 'unsupported' | 'blocked' | 'off' | 'on'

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
  return 'on'
}

export async function disablePush(): Promise<PushState> {
  const reg = await navigator.serviceWorker.getRegistration('/')
  const sub = await reg?.pushManager.getSubscription()
  if (sub) {
    await api.pushUnsubscribe(sub.endpoint).catch(() => undefined)
    await sub.unsubscribe()
  }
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
  if (sub) await api.officerPushUnsubscribe(sub.endpoint).catch(() => undefined)
  return 'off'
}
