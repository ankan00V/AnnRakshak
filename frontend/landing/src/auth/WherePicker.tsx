// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { Loader2, LocateFixed, MapPin, Search } from 'lucide-react'
import { api } from '../api/client'
import type { PlaceAt, PlaceHit, StatePlaces } from '../api/types'
import { useFarmer } from '../farmer/FarmerContext'
import { lookUpPlace } from '../lib/geocode'
import { useAsync } from '../lib/hooks'
import { placeOk } from './helpers'
import { Field, Input, Select } from './parts'

export interface Where {
  state: string
  district: string
  village: string
  taluka: string
  lat: number | null
  lon: number | null
  fromGps: boolean
  /** The farmer said they are standing in the field. Until they do, the phone's
   *  spot is where they are, not where the field is. */
  inField?: boolean
}

/** Where the field is, anywhere in India.
 *
 *  Location first: one tap fills the state, district and village and gives the
 *  exact spot the weather, spray window and outbreak radius are read at. If the
 *  farmer refuses or the phone cannot get a fix, they search for their village,
 *  or pick the state and district from the Government's list — and if their
 *  district is not in it, they type it.
 *
 *  Finding the village's name means asking someone else: BigDataCloud from
 *  this browser, or OpenStreetMap through our server (lib/geocode.ts). The line
 *  under the button says so before it is pressed, so pressing it is the
 *  farmer agreeing to it; nothing is asked until then, and what goes is the
 *  village area, not the spot.
 */
export default function WherePicker({ value, onChange, showErrors, needPoint, askInField }: {
  value: Where; onChange: (w: Where) => void; showErrors?: boolean
  /** This caller cannot save without the spot itself. Adding a field posts to
   *  a route that takes no place names in its stead, where sign-up's does:
   *  there the server looks the village up when the farmer refuses location,
   *  so sign-up leaves this off and nothing is marked wrong. */
  needPoint?: boolean
  /** Ask whether the phone is in the field, for a caller that saves the spot
   *  as the field's own. */
  askInField?: boolean
}) {
  const { t } = useFarmer()
  const places = useAsync(() => api.places(), [], 'places')
  const [locating, setLocating] = useState(false)
  const [locError, setLocError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  // The last answer, with the words it answered. What is shown is worked out
  // from it and from what is typed now, rather than reset from an effect.
  const [found, setFound] = useState<{ q: string; hits: PlaceHit[] } | null>(null)
  const typed = query.trim()
  const hits = typed.length < 3 ? null : found?.hits ?? null
  const searching = typed.length >= 3 && found?.q !== typed
  const [freeDistrict, setFreeDistrict] = useState(false)
  const [namedBy, setNamedBy] = useState<PlaceAt['source']>(null)

  const states: StatePlaces[] = places.data?.states ?? []
  const districts = states.find((s) => s.name === value.state)?.districts ?? []
  const set = (patch: Partial<Where>) => onChange({ ...value, ...patch })
  const noPoint = !!needPoint && (value.lat === null || value.lon === null)

  const locate = () => {
    if (!navigator.geolocation) return setLocError(t('locFailed'))
    setLocating(true)
    setLocError(null)
    navigator.geolocation.getCurrentPosition(
      async (p) => {
        const { latitude: lat, longitude: lon } = p.coords
        try {
          const at = await api.whereAmI(lat, lon, await lookUpPlace(lat, lon))
          setNamedBy(at.source)
          set({ lat, lon, fromGps: true, inField: undefined, state: at.state ?? value.state, district: at.district ?? value.district,
                village: at.village ?? value.village })
        } catch {
          set({ lat, lon, fromGps: true, inField: undefined })  // the spot is what matters; names can be typed
        } finally {
          setLocating(false)
        }
      },
      (err) => {
        setLocError(err.code === err.PERMISSION_DENIED ? t('locDenied') : t('locFailed'))
        setLocating(false)
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 },
    )
  }

  // Village search, a moment after the farmer stops typing.
  useEffect(() => {
    if (typed.length < 3) return
    // An answer for words since typed over is not shown under the new ones.
    let current = true
    const id = window.setTimeout(async () => {
      let results: PlaceHit[] = []
      try {
        results = (await api.findPlace(typed)).results
      } catch {
        /* no signal or no service: the same "nothing found" as an empty answer */
      }
      if (current) setFound({ q: typed, hits: results })
    }, 450)
    return () => {
      current = false
      window.clearTimeout(id)
    }
  }, [typed])

  const pick = (h: PlaceHit) => {
    set({ state: h.state ?? value.state, district: h.district ?? value.district, village: h.name,
          taluka: h.taluka ?? '', lat: h.lat, lon: h.lon, fromGps: false, inField: undefined })
    setQuery('')
    setFound(null)
  }

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-leaf/40 bg-leaf/5 p-3">
        <button type="button" onClick={locate} disabled={locating}
          className="w-full min-h-[52px] rounded-full bg-leaf-deep text-cream text-[15px] font-semibold flex items-center justify-center gap-2 disabled:opacity-60">
          {locating ? <Loader2 className="w-5 h-5 animate-spin" /> : <LocateFixed className="w-5 h-5" />}
          {value.fromGps ? t('locationSet') : t('authUseLocation')}
        </button>
        {/* One line under the button, and which line it is says whether the
            spot is still missing — a Save disabled over a point the farmer
            cannot see is a dead button. What the browser itself refused wins:
            that is the more particular thing to say. */}
        <p className={`mt-2 text-[13px] leading-snug ${locError || noPoint ? 'text-ember' : 'text-soil-dark/70'}`}>
          {locError ?? (noPoint ? t('authNeedPoint')
            : value.fromGps ? t('authLocationFilled') : t('authFieldHint'))}
        </p>
        {!value.fromGps && <p className="mt-1 text-[13px] leading-snug text-soil-dark/75">{t('authLocationNotice')}</p>}
        {/* Most people sign up at home. Taken as the field, that spot fixed the
            weather, the spray window and the outbreak radius to the house. */}
        {askInField && value.fromGps && (
          <div className="mt-3 rounded-xl bg-white p-3 ring-1 ring-soil-dark/10" role="group" aria-label={t('locConfirmTitle')}>
            <p className="text-[15px] font-semibold">{t('locConfirmTitle')}</p>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {([false, true] as const).map((yes) => (
                <button key={String(yes)} type="button" aria-pressed={value.inField === yes} onClick={() => set({ inField: yes })}
                  className={`min-h-[48px] rounded-full px-3 text-[15px] font-medium leading-tight ${value.inField === yes
                    ? 'bg-leaf-deep text-cream' : 'border border-soil-dark/20 bg-white'}`}>
                  {t(yes ? 'locConfirmYes' : 'locConfirmNo')}
                </button>
              ))}
            </div>
          </div>
        )}
        {/* OpenStreetMap's data is free on one condition: credit where it is shown. */}
        {value.fromGps && namedBy === 'osm' && (
          <p className="mt-1 text-[13px] text-soil-dark/75">
            © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer"
              className="underline underline-offset-2">OpenStreetMap</a> contributors
          </p>
        )}
      </div>

      <p className="text-center text-[13px] text-soil-dark/65">{t('authOrType')}</p>

      <Field label={t('authSearchVillage')}>
        {(aria) => (<>
        <div className="relative">
          <Input {...aria} value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('authSearchVillage')} />
          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-soil-dark/60" aria-hidden>
            {searching ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
          </span>
        </div>
        {hits && hits.length > 0 && (
          <ul className="mt-2 rounded-xl border border-soil-dark/15 bg-white divide-y divide-soil-dark/5 overflow-hidden">
            {hits.map((h, i) => (
              <li key={i}>
                <button type="button" onClick={() => pick(h)}
                  className="w-full text-left px-3 py-2.5 hover:bg-leaf/5 flex items-start gap-2">
                  <MapPin className="w-4 h-4 text-leaf-deep shrink-0 mt-0.5" />
                  <span className="text-[13px] leading-snug">
                    <span className="font-medium">{h.name}</span>
                    <span className="block text-soil-dark/75">
                      {[h.taluka, h.district, h.state].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {hits && hits.length === 0 && !searching && (
          <p className="mt-2 text-[13px] text-soil-dark/75">{t('authNoPlaces')}</p>
        )}
        </>)}
      </Field>

      <div className="space-y-4 lg:space-y-0 lg:grid lg:grid-cols-2 lg:gap-4 lg:items-start">
        <Field label={t('authState')} error={showErrors && !value.state && t('authPickState')}>
          <Select value={value.state} onChange={(v) => set({ state: v, district: '' })}>
            <option value="">{t('authPickState')}</option>
            {states.map((s) => <option key={s.name}>{s.name}</option>)}
          </Select>
        </Field>

        <Field label={t('district')} error={showErrors && !value.district && t('authPickDistrict')}>
          {(aria) => (<>
          {freeDistrict || (value.district && !districts.some((d) => d.name === value.district)) ? (
            <Input {...aria} value={value.district} onChange={(e) => set({ district: e.target.value })}
              placeholder={t('authTypeDistrict')} />
          ) : (
            <Select {...aria} value={value.district} onChange={(v) => set({ district: v })}>
              <option value="">{t('authPickDistrict')}</option>
              {districts.map((d) => (
                <option key={d.name} value={d.name}>{d.local ? `${d.name} · ${d.local}` : d.name}</option>
              ))}
            </Select>
          )}
          {!freeDistrict && (
            <button type="button" onClick={() => setFreeDistrict(true)}
              className="-ml-2 inline-flex min-h-[44px] items-center px-2 text-[14px] font-medium text-leaf-deep underline underline-offset-2">
              {t('authOtherDistrict')}
            </button>
          )}
          </>)}
        </Field>
      </div>

      {/* Stacked on a narrow phone: side by side, "Taluka / tehsil · optional"
          wrapped to two lines and pushed its box below the village box. */}
      <div className="grid gap-3 min-[400px]:grid-cols-2 min-[400px]:items-end lg:gap-4">
        <Field label={t('authTaluka')} optional
          error={showErrors && value.taluka.trim() !== '' && !placeOk(value.taluka) && t('authLettersOnly')}>
          <Input value={value.taluka} onChange={(e) => set({ taluka: e.target.value })} />
        </Field>
        <Field label={t('authVillage')} error={showErrors && (value.village.trim().length < 2 ? t('authFixField')
          : !placeOk(value.village) && t('authLettersOnly'))}>
          <Input value={value.village} onChange={(e) => set({ village: e.target.value })} />
        </Field>
      </div>
    </div>
  )
}
