// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { LocateFixed, Loader2, MapPin, X } from 'lucide-react'
import { api, ApiError } from '../../api/client'
import type { Farm } from '../../api/types'
import { useFarmer } from '../FarmerContext'

/** "Not now" holds for a week, per field: asked on every visit it was a nag,
 *  and dismissed only for the visit it came back the next morning. */
const LATER_KEY = (farmId: number) => `ar.locLater.${farmId}`
const LATER_MS = 7 * 864e5

function askedLater(farmId: number): boolean {
  try {
    const at = Number(localStorage.getItem(LATER_KEY(farmId)))
    return at > 0 && Date.now() - at < LATER_MS
  } catch {
    return false
  }
}

function rememberLater(farmId: number) {
  try {
    localStorage.setItem(LATER_KEY(farmId), String(Date.now()))
  } catch {
    /* private mode: it is asked again next visit */
  }
}

/** Everything the app says — the weather, the spraying window, irrigation, and
 *  warnings about an outbreak within 5 km — is read at the field's own spot.
 *  Until the farmer gives it we are using their district headquarters, so the
 *  app asks for it and says why.
 *
 *  The phone's position is the field's only if the farmer is standing in the
 *  field, and nothing on the phone knows that. So the spot is never saved on
 *  its own — not even when the browser already allows location, which is how
 *  a field came to be moved to the farmer's house, the market or the taluka
 *  office for good. The farmer is asked, every time, before it is saved.
 */
export default function LocationAsk({ farm, onUpdated }: { farm: Farm; onUpdated: (f: Farm) => void }) {
  const { t } = useFarmer()
  const [state, setState] = useState<'idle' | 'asking' | 'confirm' | 'saving' | 'saved' | 'denied' | 'failed' | 'far' | 'elsewhere'>('idle')
  const [hidden, setHidden] = useState(() => askedLater(farm.id))
  const [spot, setSpot] = useState<{ lat: number; lon: number; km?: number } | null>(null)

  const save = async (lat: number, lon: number, confirmFar = false) => {
    setState('saving')
    try {
      onUpdated(await api.setFarmLocation(farm.id, lat, lon, confirmFar))
      setState('saved')
    } catch (e) {
      // The phone is far from the farm's district: saved only once the
      // farmer says the field really is there, and the district moves with it.
      if (e instanceof ApiError && e.code === 'far_from_district' && !confirmFar) {
        setSpot({ lat, lon, km: Number(e.info?.km) || undefined })
        setState('far')
      } else setState('failed')
    }
  }

  const ask = () => {
    if (!navigator.geolocation) return setState('failed')
    setState('asking')
    navigator.geolocation.getCurrentPosition(
      (p) => {
        setSpot({ lat: p.coords.latitude, lon: p.coords.longitude })
        setState('confirm')
      },
      (err) => setState(err.code === err.PERMISSION_DENIED ? 'denied' : 'failed'),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    )
  }

  const later = () => {
    rememberLater(farm.id)
    setHidden(true)
  }

  useEffect(() => {
    if (state !== 'saved') return
    const id = window.setTimeout(() => setHidden(true), 4000)
    return () => window.clearTimeout(id)
  }, [state])

  // Stay a moment after saving so the farmer sees it worked, then go.
  // Demo farms are shared showcase fields: nobody opening one is standing in it.
  if (farm.is_demo || (farm.location_source === 'gps' && state !== 'saved') || hidden) return null

  const pair = 'mt-3 grid grid-cols-2 gap-2'
  const no = 'min-h-[48px] rounded-full border border-soil-dark/20 bg-white text-[15px] font-medium'
  const yes = 'min-h-[48px] rounded-full bg-leaf-deep text-cream text-[15px] font-semibold'
  return (
    <section className="rounded-2xl border border-ochre/50 bg-ochre/10 p-4">
      <div className="flex gap-3 items-start">
        <MapPin className="w-5 h-5 text-[#7a5410] shrink-0 mt-0.5" aria-hidden />
        <div className="flex-1 min-w-0">
          <h2 className="font-semibold text-[15px] leading-snug">{t('locAskTitle')}</h2>
          <p className="mt-1 text-[14px] leading-snug text-soil-dark/80">
            {t('locAskBody').replace('{district}', farm.district)}
          </p>
        </div>
        <button onClick={later} aria-label={t('locAskLater')}
          className="shrink-0 -m-2 flex h-11 w-11 items-center justify-center rounded-full text-soil-dark/70 hover:bg-soil-dark/5">
          <X className="h-5 w-5" aria-hidden />
        </button>
      </div>
      {state === 'saved' ? (
        <p role="status" className="mt-3 text-[14px] font-medium text-leaf-deep">{t('locSaved')}</p>
      ) : state === 'confirm' && spot ? (
        <div className="mt-3 rounded-xl bg-white/70 border border-ochre/40 p-3">
          <p className="text-[15px] font-semibold">{t('locConfirmTitle')}</p>
          <p className="mt-1 text-[14px] text-soil-dark/80">{t('locConfirmBody')}</p>
          <div className={pair}>
            <button onClick={() => { setSpot(null); setState('elsewhere') }} className={no}>{t('locConfirmNo')}</button>
            <button onClick={() => { void save(spot.lat, spot.lon) }} className={yes}>{t('locConfirmYes')}</button>
          </div>
        </div>
      ) : (state === 'far' || state === 'saving') && spot?.km !== undefined ? (
        <div className="mt-3 rounded-xl bg-white/70 border border-ochre/40 p-3">
          <p className="text-[14px] font-semibold">
            {t('locFarTitle').replace('{km}', String(spot.km)).replace('{district}', farm.district)}
          </p>
          <p className="mt-1 text-[14px] text-soil-dark/80">{t('locFarBody')}</p>
          <div className={pair}>
            <button onClick={() => { setSpot(null); setState('idle') }} disabled={state === 'saving'} className={no}>{t('locAskLater')}</button>
            <button onClick={() => { void save(spot.lat, spot.lon, true) }} disabled={state === 'saving'} className={yes}>
              {state === 'saving' ? <Loader2 className="mx-auto h-4 w-4 motion-safe:animate-spin" aria-hidden /> : t('locFarYes')}
            </button>
          </div>
        </div>
      ) : (
        <>
          <button onClick={ask} disabled={state === 'asking' || state === 'saving'}
            className="mt-3 w-full min-h-[48px] rounded-full bg-leaf-deep text-cream text-[15px] font-semibold flex items-center justify-center gap-2 disabled:opacity-60">
            {state === 'asking' || state === 'saving'
              ? <Loader2 className="w-4 h-4 motion-safe:animate-spin" aria-hidden />
              : <LocateFixed className="w-4 h-4" aria-hidden />}
            {t('locAskCta')}
          </button>
          <p role={state === 'denied' || state === 'failed' ? 'alert' : undefined} className="mt-2 text-[14px] text-soil-dark/80">
            {state === 'denied' ? t('locDenied') : state === 'failed' ? t('locFailed') : t('locAskStanding')}
          </p>
        </>
      )}
    </section>
  )
}
