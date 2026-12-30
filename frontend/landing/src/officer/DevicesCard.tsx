// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { Loader2, MonitorSmartphone } from 'lucide-react'
import { api } from '../api/client'
import { deviceId } from '../auth/device'
import { noteTrusted } from '../auth/trusted'
import { Card, Pill } from '../ui/kit'
import { OError, useOT } from './lang'

type Devices = Awaited<ReturnType<typeof api.myDevices>>

/** Where this officer has signed in from, and which browsers may sign them in
 *  with one tap (backend/app/browsers.py). A browser is recognised by its
 *  FingerprintJS id, kept on the server only as a keyed hash.
 *
 *  `shared` is the demo officer: every visitor at once, so nobody's browser is
 *  asked about, listed to the others, or trusted. */
export default function DevicesCard({ shared = false }: { shared?: boolean }) {
  const { t } = useOT()
  return (
    <Card className="p-5 lg:p-6 space-y-3">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
        <MonitorSmartphone className="h-4 w-4 text-leaf" aria-hidden /> {t('offDevicesTitle')}
      </h2>
      <p className="text-[13px] text-soil-dark/70">{t(shared ? 'offDevicesDemo' : 'offDevicesSub')}</p>
      {!shared && <Browsers />}
    </Card>
  )
}

function Browsers() {
  const { t, lang, date } = useOT()
  const [id, setId] = useState<string | undefined>()
  const [data, setData] = useState<Devices | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const load = async (device?: string) => {
    setError(null)
    try {
      setData(await api.myDevices(device))
    } catch (e) {
      setError(e as Error)
    }
  }
  useEffect(() => {
    void deviceId().then((d) => { setId(d); void load(d) })
  }, [])

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await f()
      await load(id)
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const day = (iso: string) => date(iso, { day: 'numeric', month: 'short', year: 'numeric' })
  // The server says "Chrome on Windows", or "a browser on an unknown system".
  // The names are the same in every language; the words around them are not.
  const named = (browser: string) =>
    browser.split(' on ').filter((x) => !/^an? /.test(x)).join(' · ') || t('offUnknownBrowser')
  const here = data?.devices.find((d) => d.this)
  const note = 'rounded-xl bg-[#f6f1e6] p-3 text-[13px] text-soil-dark/75'

  return (
    <>
      {!data && !error && <Loader2 className="h-5 w-5 animate-spin text-soil-dark/50" aria-label={t('offLoading')} />}

      {data && id && !here?.trusted_until && (
        data.can_trust ? (
          <button type="button" disabled={busy} onClick={() => void run(() => api.deviceTrust(id, lang).then(() => noteTrusted('expert')))}
            className="flex min-h-[44px] w-full items-center justify-center gap-2 rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-cream disabled:opacity-60">
            {busy && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
            {t('offTrustBrowser', { n: data.trust_days })}
          </button>
        ) : data.recognised && <p className={note}>{t('offTrustNeedsCode')}</p>
      )}
      {data && !data.recognised && <p className={note}>{t('deviceUnreadable')}</p>}

      {data && data.devices.length > 0 && (
        <ul className="space-y-2">
          {data.devices.map((d) => (
            <li key={d.id} className="rounded-xl bg-[#fbf8f1] p-3 ring-1 ring-soil-dark/10">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[14px] font-semibold text-soil-dark">{named(d.browser)}</span>
                {d.this && <Pill tone="dark">{t('offThisBrowser')}</Pill>}
                {d.trusted_until && <Pill tone="leaf">{t('deviceUntil', { on: day(d.trusted_until) })}</Pill>}
              </div>
              <p className="mt-1 text-[13px] text-soil-dark/70">
                {t('offBrowserDates', { first: day(d.first_seen), last: day(d.last_seen) })}
              </p>
              {d.trusted_until && (
                <button type="button" disabled={busy} onClick={() => void run(() => api.untrustDevice(d.id).then(() => { if (d.this) noteTrusted(null) }))}
                  aria-label={`${t('offStopTrusting')}: ${named(d.browser)}`}
                  className="mt-1 min-h-[44px] text-[13px] font-medium text-ember underline underline-offset-2 disabled:opacity-60">
                  {t('offStopTrusting')}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {data && data.devices.length === 0 && <p className="text-[13px] text-soil-dark/70">{t('offNoBrowsers')}</p>}
      {error && <OError error={error} onRetry={data ? undefined : () => void load(id)} />}
    </>
  )
}
