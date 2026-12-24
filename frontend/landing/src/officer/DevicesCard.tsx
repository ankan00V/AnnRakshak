// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { MonitorSmartphone } from 'lucide-react'
import { api, ApiError } from '../api/client'
import { deviceId } from '../auth/device'
import { Card, Pill } from '../ui/kit'

type Devices = Awaited<ReturnType<typeof api.myDevices>>

const day = (iso: string) => new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })

/** Where this officer has signed in from, and which browsers may sign them in
 *  with one tap (backend/app/devices.py). A browser is recognised by its
 *  FingerprintJS id, kept on the server only as a keyed hash. */
export default function DevicesCard() {
  const [id, setId] = useState<string | undefined>()
  const [data, setData] = useState<Devices | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = async (device?: string) => {
    try {
      setData(await api.myDevices(device))
    } catch (e) {
      setError((e as ApiError).message)
    }
  }
  useEffect(() => {
    void deviceId().then((d) => { setId(d); void load(d) })
  }, [])

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await f()
      await load(id)
    } catch (e) {
      setError((e as ApiError).message)
    } finally {
      setBusy(false)
    }
  }

  const here = data?.devices.find((d) => d.this)
  return (
    <Card className="p-5 lg:p-6 space-y-3">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
        <MonitorSmartphone className="h-4 w-4 text-leaf" /> Sign-in &amp; devices
      </h2>
      <p className="text-[13px] text-soil-dark/70">
        Two ways in: a one-time code by email, or one tap on a browser you trust. You get an email when your
        account opens on a browser it has not seen.
      </p>

      {data && id && !here?.trusted_until && (
        data.can_trust ? (
          <button disabled={busy} onClick={() => void run(() => api.deviceTrust(id, 'en'))}
            className="min-h-[44px] w-full rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-cream disabled:opacity-60">
            Trust this browser for {data.trust_days} days
          </button>
        ) : (
          <p className="rounded-xl bg-[#f6f1e6] p-3 text-[13px] text-soil-dark/75">
            To trust this browser, sign out and sign in again with a one-time code, then tick “Trust this device”.
          </p>
        )
      )}
      {data && !data.recognised && (
        <p className="rounded-xl bg-[#f6f1e6] p-3 text-[13px] text-soil-dark/75">
          This browser cannot be recognised (a blocker or private window), so it can only sign in with a code.
        </p>
      )}

      <ul className="space-y-2">
        {data?.devices.map((d) => (
          <li key={d.id} className="rounded-xl bg-[#fbf8f1] p-3 ring-1 ring-soil-dark/10">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[14px] font-semibold text-soil-dark">{d.browser}</span>
              {d.this && <Pill tone="dark">This browser</Pill>}
              {d.trusted_until && <Pill tone="leaf">One tap until {day(d.trusted_until)}</Pill>}
            </div>
            <p className="mt-1 text-[12px] text-soil-dark/65">First {day(d.first_seen)} · last {day(d.last_seen)}</p>
            {d.trusted_until && (
              <button disabled={busy} onClick={() => void run(() => api.untrustDevice(d.id))}
                className="mt-2 min-h-[36px] text-[13px] font-medium text-ember underline underline-offset-2 disabled:opacity-60">
                Stop trusting
              </button>
            )}
          </li>
        ))}
        {data && data.devices.length === 0 && (
          <li className="text-[13px] text-soil-dark/65">No browsers recorded yet: they are noted from your next sign-in.</li>
        )}
      </ul>
      {error && <p role="alert" className="text-[13px] text-ember">{error}</p>}
    </Card>
  )
}
