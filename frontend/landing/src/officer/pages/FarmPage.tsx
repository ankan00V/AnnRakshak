// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { ArrowLeft, Droplets, MapPin, Phone, Radio, Sprout } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import type { FarmDevice } from '../../api/types'
import { api } from '../../api/client'
import { useAuth } from '../../auth/AuthContext'
import { useAsync } from '../../lib/hooks'
import { Card, Pill } from '../../ui/kit'
import { useToast } from '../../ui/Toast'
import { ContactLine, ContactLog, RecordAnswer } from '../../expert/FarmerTalk'
import { CallFarmer, outcomeWord, reasonText, triggerWord } from '../../expert/ExpertConsole'
import { OError, useOT } from '../lang'
import { PanelBone, pct } from '../panels'

const LEVEL: Record<string, 'ember' | 'ochre' | 'neutral'> = { high: 'ember', medium: 'ochre', low: 'neutral' }
const LEVEL_WORD: Record<string, string> = { high: 'offRiskHigh', medium: 'offRiskMedium', low: 'offRiskLow' }

/** Most farmers ring the office rather than open the app. The answer belongs on
 *  the alert either way, which is also the only way the follow-up numbers stop
 *  reading zero. */
function RecordIt({ alertId, onDone }: { alertId: number; onDone: () => void }) {
  const { t } = useOT()
  const [busy, setBusy] = useState(false)
  const { say, complain } = useToast()
  const record = async (outcome: 'found' | 'nothing_found') => {
    setBusy(true)
    try {
      await api.recordInspection(alertId, outcome)
      say(outcome === 'found' ? t('offRecordedFound') : t('offRecordedNothing'))
      onDone()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <span className="flex items-center gap-1.5">
      <button onClick={() => record('found')} disabled={busy}
        className="min-h-[36px] rounded-full border border-ember/40 px-3 text-[13px] font-medium text-ember hover:bg-ember/5 disabled:opacity-50">
        {t('offFoundIt')}
      </button>
      <button onClick={() => record('nothing_found')} disabled={busy}
        className="min-h-[36px] rounded-full border border-soil-dark/20 px-3 text-[13px] hover:bg-soil-dark/5 disabled:opacity-50">
        {t('offNothing')}
      </button>
    </span>
  )
}

/** One farm, everything the office knows about it — what an officer wants in
 *  front of them before they ring the farmer or send somebody out. */
export default function FarmPage() {
  const { id } = useParams()
  const { t, date, lang } = useOT()
  const d = useAsync(() => api.farmDossier(Number(id), lang), [id, lang])
  // The shared demo fields are read by every visitor and answered by none.
  const demo = useAuth().me?.is_demo === true

  if (d.error) return <Card className="p-4"><OError error={d.error} onRetry={d.reload} /></Card>
  if (!d.data) return <PanelBone rows={8} />
  const { farm } = d.data
  // Theirs to ring, and so theirs to write down (auth.works_farm).
  const mayWrite = !demo && !farm.phone_held

  return (
    <>
      <Link to="/officer/queue" className="inline-flex min-h-[44px] items-center gap-1 text-sm text-soil-dark/70 hover:text-soil-dark">
        <ArrowLeft className="w-4 h-4" /> {t('offQueue')}
      </Link>

      <Card className="p-5 lg:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="font-instrument-serif text-3xl leading-tight">{farm.farmer_name}</h1>
            <p className="text-sm text-soil-dark/70 flex items-center gap-1.5 mt-1">
              <MapPin className="w-3.5 h-3.5" />
              {[farm.village, farm.district].filter(Boolean).join(' · ')}
            </p>
            <p className="text-sm text-soil-dark/70 flex items-center gap-1.5 mt-1">
              <Sprout className="w-3.5 h-3.5" />
              {farm.crop_name}{farm.variety ? ` (${farm.variety})` : ''} · {farm.stage_name} · {farm.das} {t('offDays')} · {farm.area_acres} {t('offAcres')}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {d.data.open_problems > 0 && <Pill tone="ember">{t('offNOpen', { n: d.data.open_problems })}</Pill>}
            {d.data.inspection_rate != null && (
              <Pill tone="neutral">{t('offInspectedRate', { pct: pct(d.data.inspection_rate) })}</Pill>
            )}
            {d.data.found_rate != null && (
              <Pill tone="ochre">{t('offFoundRate', { pct: pct(d.data.found_rate) })}</Pill>
            )}
          </div>
        </div>
        {/* The farmer first; the Kisan Call Centre was the only number here,
            so an officer could ring a helpline but not the farmer. */}
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-soil-dark/[0.07] pt-4">
          <CallFarmer phone={farm.phone} held={farm.phone_held} name={farm.farmer_name} />
          <a href="tel:18001801551" className="inline-flex min-h-[44px] items-center gap-1.5 rounded-full border border-soil-dark/20 px-4 text-[13px] font-medium">
            <Phone className="w-3.5 h-3.5" /> {t('offKcc')}
          </a>
          {mayWrite && <ContactLog farmId={farm.id} onDone={d.reload} />}
        </div>
      </Card>

      {/* What the app asked and nobody answered: ring, and write it down here. */}
      {mayWrite && (d.data.followups_due ?? []).map((f) => (
        <Card key={f.id} className="bg-[#fdf5e6] p-5">
          <h2 className="mb-4 text-[17px] font-semibold leading-snug">
            {t('offRecTitle', { name: f.name ?? farm.crop_name })}
            <span className="block text-[13px] font-normal text-soil-dark/70">{t('offRecAsked', { date: date(f.due_on) })}</span>
          </h2>
          <RecordAnswer id={f.id} onDone={d.reload} />
        </Card>
      ))}

      {((d.data.contacts?.length ?? 0) > 0 || (d.data.sprays?.length ?? 0) > 0) && (
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <Card className="p-4">
            <h2 className="text-[13px] font-semibold text-soil-dark/70">{t('offContacts')}</h2>
            {!d.data.contacts?.length ? <p className="mt-3 text-sm text-soil-dark/70">{t('offNoneRecorded')}</p> : (
              <div className="mt-3 space-y-2">{d.data.contacts.slice(0, 6).map((c) => <ContactLine key={c.id} c={c} />)}</div>
            )}
          </Card>
          <Card className="p-4">
            <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-soil-dark/70"><Droplets className="h-3.5 w-3.5" aria-hidden /> {t('offSprays')}</h2>
            {!d.data.sprays?.length ? <p className="mt-3 text-sm text-soil-dark/70">{t('offNoneRecorded')}</p> : (
              <ul className="mt-3 divide-y divide-soil-dark/10">
                {d.data.sprays.map((s, i) => (
                  <li key={i} className="flex justify-between gap-3 py-2 text-sm">
                    <span className="min-w-0 font-medium">{s.product || t('offSprayUnnamed')}</span>
                    <span className="shrink-0 tabular-nums text-soil-dark/70">{date(s.on)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <h2 className="text-[13px] font-semibold  text-soil-dark/70">{t('offAlertsToFarm')}</h2>
          {d.data.alerts.length === 0 ? (
            <p className="mt-3 text-sm text-soil-dark/70">{t('offNoAlertField')}</p>
          ) : (
            <ul className="mt-3 divide-y divide-soil-dark/10">
              {d.data.alerts.map((a) => (
                <li key={a.id} className="py-2.5 flex flex-wrap items-center justify-between gap-3">
                  <span className="min-w-0">
                    <span className="block text-sm font-medium truncate">{a.name}</span>
                    <span className="block text-[12px] text-soil-dark/70">{date(a.issued_on)} · {triggerWord(a.trigger, t)}</span>
                  </span>
                  <span className="flex flex-wrap items-center gap-1.5">
                    <Pill tone={LEVEL[a.level] ?? 'neutral'}>{t(LEVEL_WORD[a.level] ?? a.level)}</Pill>
                    {/* Green only for a field somebody checked. One that closed
                        with no answer can still be answered when the farmer rings. */}
                    {(a.outcome || demo) && (
                      <Pill tone={a.outcome === 'found' ? 'ember' : a.outcome === 'nothing_found' ? 'leaf' : 'neutral'}>{outcomeWord(a.outcome, t)}</Pill>
                    )}
                    {!demo && (!a.outcome || a.outcome === 'expired') && <RecordIt alertId={a.id} onDone={d.reload} />}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-4">
          <h2 className="text-[13px] font-semibold  text-soil-dark/70">{t('offCasesVerdicts')}</h2>
          {d.data.cases.length === 0 && d.data.confirmations.length === 0 ? (
            <p className="mt-3 text-sm text-soil-dark/70">{t('offNothingEscalated')}</p>
          ) : (
            <>
              <ul className="mt-3 space-y-1.5">
                {d.data.cases.map((c) => (
                  <li key={c.id}>
                    {/* Straight to the case. It went to a queue search by the
                        farmer's name, which also matched their neighbours. */}
                    <Link to={`/officer/queue?case=${c.id}&status=all`}
                      className="flex min-h-[44px] items-center justify-between gap-3 rounded-xl px-2 py-1.5 hover:bg-cream">
                      <span className="text-sm">
                        {t('offCaseN', { id: c.id })}
                        <span className="text-soil-dark/70"> · {c.name ?? reasonText(c.reason, t)}</span>
                      </span>
                      <Pill tone={c.status === 'open' ? 'ochre' : c.status === 'pending_lab' ? 'neutral' : 'leaf'}>
                        {t(c.status === 'open' ? 'offOpen' : c.status === 'pending_lab' ? 'offWithLab' : 'offResolved')}
                      </Pill>
                    </Link>
                  </li>
                ))}
              </ul>
              {d.data.confirmations.length > 0 && (
                <ul className="mt-3 border-t border-soil-dark/10 pt-3 space-y-2">
                  {d.data.confirmations.map((c) => (
                    <li key={c.case_id} className="text-sm">
                      <Link to={`/officer/queue?case=${c.case_id}&status=all`} className="font-medium hover:text-leaf-deep hover:underline underline-offset-2">
                        {c.final_name ?? c.final_label.replace(/_/g, ' ')}
                      </Link>
                      <span className="text-soil-dark/70"> · {t('offVerdictBy', { verdict: t(`offVerdict_${c.verdict}`), name: c.expert, date: date(c.on) })}</span>
                      {c.amended && <Pill tone="ochre" className="ml-1.5 !py-0.5">{t('offAmendedTag')}</Pill>}
                      {c.notes && <span className="block text-[13px] text-soil-dark/70">“{c.notes}”</span>}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </Card>
      </div>

      <Devices farmId={farm.id} district={farm.district} mayAdd={d.data.may_add_device} />
    </>
  )
}

const DEVICE_KIND: Record<FarmDevice['kind'], string> = {
  sensor: 'deviceKindSensor', trap: 'deviceKindTrap', both: 'deviceKindBoth',
}

/** The traps and probes posting to this field, for the desk that usually hangs
 *  them. An officer installs the pheromone trap and flashes the counter; asking
 *  the farmer to read a key back over the telephone is how keys end up in a
 *  WhatsApp group. The key is shown once, here, and never served again.
 *
 *  Only while the field is this officer's work, and a key given for a case
 *  ends with it, so the form says so before the trap is hung. A supervisor's
 *  lasts as long as the district is theirs. */
function Devices({ farmId, district, mayAdd }: { farmId: number; district: string; mayAdd: boolean }) {
  const { t, date } = useOT()
  const { me } = useAuth()
  const covers = me?.profile?.supervisor === true && (me.profile.districts ?? []).includes(district)
  const d = useAsync(() => api.devices(farmId), [farmId])
  const [label, setLabel] = useState('')
  const [kind, setKind] = useState<FarmDevice['kind']>('sensor')
  const [busy, setBusy] = useState(false)
  const [fresh, setFresh] = useState<FarmDevice | null>(null)
  const [error, setError] = useState<Error | null>(null)

  const add = async () => {
    setBusy(true)
    setError(null)
    try {
      setFresh(await api.addDevice(farmId, label.trim(), kind))
      setLabel('')
      d.reload()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (id: number) => {
    setError(null)
    try {
      await api.revokeDevice(farmId, id)
      if (fresh?.id === id) setFresh(null)
      d.reload()
    } catch (e) {
      setError(e as Error)  // a key believed revoked must really be revoked
    }
  }

  const rows = d.data ?? []
  return (
    <Card className="p-4">
      <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-soil-dark/70">
        <Radio className="h-3.5 w-3.5" aria-hidden /> {t('devicesTitle')}
      </h2>
      {rows.length === 0 ? (
        <p className="mt-3 text-sm text-soil-dark/70">{t('offNoDevice')}</p>
      ) : (
        <ul className="mt-3 divide-y divide-soil-dark/10">
          {rows.map((x) => (
            <li key={x.id} className="flex items-center justify-between gap-3 py-2.5">
              <span className="min-w-0">
                <span className={`block truncate text-sm font-medium ${x.revoked ? 'text-soil-dark/50 line-through' : ''}`}>{x.label}</span>
                <span className="block text-[12px] text-soil-dark/70">
                  {t(DEVICE_KIND[x.kind])} · {x.token_prefix}… · {x.last_seen_at
                    ? `${t('deviceReadings', { n: x.readings })} · ${t('deviceLastSeen', { when: date(x.last_seen_at) })}` : t('deviceQuiet')}
                  {x.added_by && ` · ${t('deviceAddedBy', { name: x.yours ? t('offYou') : x.added_by })}`}
                </span>
              </span>
              {!x.revoked && x.quiet && x.last_seen_at && <Pill tone="ochre">{t('deviceStopped')}</Pill>}
              {x.revoked ? <Pill tone="neutral">{t('deviceRevoked')}</Pill> : x.may_stop && (
                <button onClick={() => void revoke(x.id)}
                  className="shrink-0 rounded-full px-3 py-1.5 text-[13px] font-medium text-ember hover:bg-ember/10">
                  {t('deviceRevoke')}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {fresh?.token && (
        <div className="mt-3 rounded-xl bg-[#fdf5e6] p-3">
          <p className="text-[13px] font-medium text-[#7a4f12]">
            {t('deviceKeyOnce')}
          </p>
          <code className="mt-1.5 block break-all font-mono text-[12px]">{fresh.token}</code>
        </div>
      )}
      {!mayAdd ? (
        <p className="mt-3 border-t border-soil-dark/10 pt-3 text-[13px] text-soil-dark/70">{t('offDeviceWho')}</p>
      ) : (
        <>
          <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-soil-dark/10 pt-3">
            <label className="min-w-[180px] flex-1 text-[12px] font-semibold text-soil-dark/70">
              {t('deviceLabel')}
              <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={60}
                placeholder={t('deviceLabelHint')}
                className="mt-1 w-full min-h-[40px] rounded-xl bg-[#f8f6f0] px-3 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]" />
            </label>
            <label className="text-[12px] font-semibold text-soil-dark/70">
              {t('deviceKind')}
              <select value={kind} onChange={(e) => setKind(e.target.value as FarmDevice['kind'])}
                className="mt-1 min-h-[40px] rounded-xl bg-[#f8f6f0] px-3 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
                <option value="sensor">{t('deviceKindSensor')}</option>
                <option value="trap">{t('deviceKindTrap')}</option>
                <option value="both">{t('deviceKindBoth')}</option>
              </select>
            </label>
            <button onClick={add} disabled={busy || label.trim() === ''}
              className="min-h-[40px] rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50">
              {t('deviceAdd')}
            </button>
          </div>
          {!covers && <p className="mt-2 text-[13px] text-soil-dark/70">{t('offDeviceLasts')}</p>}
        </>
      )}
      {error && <div className="mt-2"><OError error={error} /></div>}
    </Card>
  )
}
