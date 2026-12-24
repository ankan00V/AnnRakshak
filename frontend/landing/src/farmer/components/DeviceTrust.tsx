// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { Loader2, MonitorSmartphone } from 'lucide-react'
import { api, ApiError } from '../../api/client'
import { deviceId } from '../../auth/device'
import { bcp47 } from '../../lib/i18n'
import { useFarmer } from '../FarmerContext'
import { PANEL } from '../tokens'
import { PanelHead } from '../ui'

type Devices = Awaited<ReturnType<typeof api.myDevices>>

/** A farmer's one-tap sign-in, on their profile: which phones may sign them in
 *  without a code and until when, a way to stop any of them, and a way to
 *  trust this one. The same rules as an officer's (backend/app/devices.py):
 *  only a session begun with a code may trust, trust lasts 30 days, signing
 *  out forgets it. A farmer's browsers are recorded only when they trust one,
 *  so the list holds trusted phones and nothing else. */
export default function DeviceTrust() {
  const { t, lang } = useFarmer()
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

  const day = (iso: string) => new Date(iso).toLocaleDateString(bcp47(lang), { day: 'numeric', month: 'short' })
  const trusted = (data?.devices ?? []).filter((d) => d.trusted_until)
  const hereTrusted = trusted.some((d) => d.this)

  return (
    <section className={`${PANEL} p-5`}>
      <PanelHead icon={MonitorSmartphone} title={t('deviceTitle')} sub={t('deviceSub')} />

      {!data && !error && <Loader2 className="mt-4 h-5 w-5 animate-spin text-soil-dark/50" aria-label="…" />}

      {trusted.length > 0 && (
        <ul className="mt-4 space-y-2">
          {trusted.map((d) => (
            <li key={d.id} className="flex items-center gap-3 rounded-2xl bg-[#f1f6ec] p-3 ring-1 ring-[#2f5a24]/10">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[15px] font-semibold text-soil-dark">
                  {d.this ? t('deviceThis') : d.browser}
                </span>
                <span className="block text-[13px] text-[#2f5a24]">{t('deviceUntil').replace('{on}', day(d.trusted_until!))}</span>
              </span>
              <button type="button" disabled={busy} onClick={() => void run(() => api.untrustDevice(d.id))}
                className="min-h-[44px] shrink-0 rounded-full bg-white px-4 text-[14px] font-semibold text-ember ring-1 ring-ember/30 disabled:opacity-60">
                {t('deviceStop')}
              </button>
            </li>
          ))}
        </ul>
      )}

      {data && id && !hereTrusted && (
        data.can_trust ? (
          <button type="button" disabled={busy} onClick={() => void run(() => api.deviceTrust(id, lang))}
            className="mt-4 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-full bg-[#1d4a2c] px-4 text-[15px] font-semibold text-cream disabled:opacity-60">
            {busy && <Loader2 className="h-5 w-5 animate-spin" />}
            {t('deviceTrustHere').replace('{n}', String(data.trust_days))}
          </button>
        ) : (
          <p className="mt-4 rounded-2xl bg-[#f6f1e6] p-3 text-[14px] text-soil-dark/75">{t('deviceNeedsCode')}</p>
        )
      )}
      {data && !data.recognised && (
        <p className="mt-4 rounded-2xl bg-[#f6f1e6] p-3 text-[14px] text-soil-dark/75">{t('deviceUnreadable')}</p>
      )}
      {error && <p role="alert" className="mt-3 text-[13px] text-ember">{error}</p>}
    </section>
  )
}
