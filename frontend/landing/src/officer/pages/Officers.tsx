// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { BadgeCheck, ClipboardList, Crown, Loader2, MapPinned, ShieldOff, UserPlus, Users, UserX, X } from 'lucide-react'
import { api, ApiError } from '../../api/client'
import type { PendingOfficer, RosterOfficer } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { useAuth } from '../../auth/AuthContext'
import { Card, Pill } from '../../ui/kit'
import { useToast } from '../../ui/Toast'
import { OError, useOT } from '../lang'
import { OfficerLoadPanel, PageHead, PanelBone, pct, StatCard } from '../panels'

/** Staff. Who is carrying what, who is still waiting to be let in, and who
 *  holds the rank — verification is a real decision the district office makes
 *  by hand, and so is taking it back.
 *
 *  The page could only say yes. A fake sign-up sat in the list for ever, a
 *  badge could not be taken back, and rank could not be granted at all; the
 *  list also showed sign-ups from districts this supervisor may not decide
 *  on, whose Verify button then answered 403. */
export default function Officers() {
  const { me } = useAuth()
  const { t } = useOT()
  // The whole screen is the office's staffing: colleagues by name, what each
  // carries, who is waiting to be let in, and how fast each desk clears. An
  // officer has their own queue; this is not theirs to read.
  const mayVerify = me?.profile?.supervisor === true
  const [district, setDistrict] = useState('')
  const pending = useAsync(() => (mayVerify ? api.pendingOfficers() : Promise.resolve([])), [mayVerify])
  const roster = useAsync(() => (mayVerify ? api.roster(district || undefined) : Promise.resolve([])), [mayVerify, district])
  const load = useAsync(() => (mayVerify ? api.workload() : Promise.resolve(null)), [mayVerify])

  if (!mayVerify) {
    // Reached by typing the URL: the tab is not shown to an officer, the
    // server refuses each of these reads, and a page of refusals reads like a
    // fault. Say what it is instead.
    return (
      <>
        <PageHead title={t('offOfficers')} purpose={t('offStaffing')} />
        <Card className="p-5 text-sm text-soil-dark/70">
          {t('offNotYoursToSee')}{' '}
          <Link to="/officer/queue" className="text-leaf-deep font-medium underline underline-offset-2">{t('offQueue')}</Link>
        </Card>
      </>
    )
  }

  const myDistricts = me?.profile?.districts ?? []
  const waiting = (pending.data ?? []).filter((o) => !district || o.districts.includes(district))

  return (
    <>
      <PageHead title={t('offOfficers')} purpose={t('offOfficersPurpose')}>
        {myDistricts.length > 1 && (
          <select value={district} onChange={(e) => setDistrict(e.target.value)} aria-label={t('offDistrict')}
            className="min-h-[44px] rounded-2xl bg-white px-3.5 text-[14px] ring-1 ring-soil-dark/10 focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
            <option value="">{t('offEveryDistrict')}</option>
            {myDistricts.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        )}
      </PageHead>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
        <StatCard icon={Users} tone="green" value={roster.data?.length} label={t('offVerifiedOfficers')} />
        <StatCard icon={MapPinned} tone="violet" value={load.data ? new Set(load.data.officers.flatMap((o) => o.districts)).size : undefined} label={t('offDistrictsCovered')} />
        <StatCard icon={ClipboardList} tone="amber" value={load.data?.open_total} label={t('offOpenCases')} to="/officer/queue" />
        <StatCard icon={UserPlus} tone="red" value={pending.data ? waiting.length : undefined} label={t('offWaitingVerify')} />
      </div>

      <Card className="p-5 lg:p-6">
        <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight"><UserPlus className="w-4 h-4 text-ochre" /> {t('offWaitingVerify')}</h2>
        <p className="text-[13px] text-soil-dark/70 mt-0.5">{t('offWaitingVerifySub')}</p>
        {pending.error && <div className="mt-3"><OError error={pending.error} onRetry={pending.reload} /></div>}
        {!pending.data ? <div className="mt-4"><PanelBone rows={3} /></div>
          : waiting.length === 0 ? (
            <p className="mt-4 text-sm text-soil-dark/70">{t('offNobodyWaiting')}</p>
          ) : (
            <ul className="mt-4 divide-y divide-soil-dark/10">
              {waiting.map((o) => (
                <Pending key={o.user_id} o={o} readOnly={!!me?.is_demo} onDone={() => { pending.reload(); roster.reload() }} />
              ))}
            </ul>
          )}
      </Card>

      <Roster rows={roster.data} error={roster.error} reload={roster.reload} readOnly={!!me?.is_demo} />
      {!me?.is_demo && myDistricts.length > 0 && <AddToDistrict districts={myDistricts} onDone={roster.reload} />}
      <OfficerLoadPanel />
      <Performance />
      <TheRecord />
    </>
  )
}

/** One sign-up: who they say they are, who can vouch for them, and the two
 *  answers the office can give. */
function Pending({ o, readOnly, onDone }: { o: PendingOfficer; readOnly: boolean; onDone: () => void }) {
  const { t, date } = useOT()
  const { say, complain } = useToast()
  const [busy, setBusy] = useState<'verify' | 'decline' | null>(null)

  const act = async (what: 'verify' | 'decline') => {
    let reason: string | undefined
    if (what === 'decline') {
      const r = window.prompt(t('offDeclineWhy', { name: o.name }))
      if (r === null) return   // the officer thought better of it
      reason = r.trim() || undefined
    }
    setBusy(what)
    try {
      if (what === 'verify') await api.verifyOfficer(o.user_id, true)
      else await api.declineOfficer(o.user_id, reason)
      say(t(what === 'verify' ? 'offVerifiedToast' : 'offDeclinedToast', { name: o.name }))
      onDone()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <li className="py-3 flex flex-wrap items-center gap-3">
      <span className="flex-1 min-w-0">
        <span className="block text-sm font-medium">{[o.salutation_name, o.name].filter(Boolean).join(' ')}</span>
        <span className="block text-[13px] text-soil-dark/70">
          {o.designation.replace(/_/g, ' ')} · {o.organisation} · {o.employee_id}
        </span>
        <span className="mt-1 flex flex-wrap gap-1">
          <Pill>{o.qualification_other ?? o.qualification.replace(/_/g, ' ')}</Pill>
          {o.speciality_other && <Pill>{o.speciality_other}</Pill>}
          <Pill>{t('offYears', { n: o.experience_years })}</Pill>
          {o.districts.slice(0, 3).map((d) => <Pill key={d} tone="leaf">{d}</Pill>)}
          {o.districts.length > 3 && <Pill tone="leaf">+{o.districts.length - 3}</Pill>}
        </span>
        {/* Verifying somebody used to mean deciding from a name and an
            employee ID. This is the office they give, and the person who can
            confirm they work there — which is the check: a phone call. */}
        {o.office && (
          <span className="mt-1 block text-[13px] text-soil-dark/70">
            {o.office}{o.office_phone ? ` · ${o.office_phone}` : ''}
            {o.posted_since ? ` · ${t('offInPostSince', { date: date(o.posted_since, { month: 'short', year: 'numeric' }) })}` : ''}
          </span>
        )}
        {o.reporting && (
          <span className="mt-1 block text-[13px]">
            <span className="text-soil-dark/70">{t('offVouchedBy')} </span>
            <span className="font-medium">{o.reporting.name}</span>
            <span className="text-soil-dark/70">, {o.reporting.designation} · </span>
            <a href={o.reporting.contact.includes('@') ? `mailto:${o.reporting.contact}` : `tel:${o.reporting.contact}`}
              className="text-leaf-deep underline underline-offset-2">{o.reporting.contact}</a>
          </span>
        )}
      </span>
      {!readOnly && <span className="flex flex-wrap gap-2">
        <button onClick={() => void act('verify')} disabled={busy !== null}
          className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-white disabled:opacity-60">
          {busy === 'verify' ? <Loader2 className="w-4 h-4 animate-spin" /> : <BadgeCheck className="w-4 h-4" />} {t('offVerify')}
        </button>
        <button onClick={() => void act('decline')} disabled={busy !== null}
          className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-[#9a2f17] ring-1 ring-[#b5381c]/30 hover:bg-[#fdf0ed] disabled:opacity-60">
          {busy === 'decline' ? <Loader2 className="w-4 h-4 animate-spin" /> : <UserX className="w-4 h-4" />} {t('offDecline')}
        </button>
      </span>}
    </li>
  )
}

/** The officers already let in: who holds the rank, and the decisions a
 *  supervisor can take about each — the rank, the badge itself, and, for one
 *  who works other districts too, their place in this supervisor's own. */
function Roster({ rows, error, reload, readOnly }: {
  rows: RosterOfficer[] | null; error: Error | null; reload: () => void; readOnly: boolean
}) {
  const { t } = useOT()
  const { say, complain } = useToast()
  const [busy, setBusy] = useState<number | null>(null)

  const change = async (o: RosterOfficer, what: 'rank' | 'revoke') => {
    if (what === 'revoke' && !window.confirm(t('offRevokeConfirm', { name: o.name }))) return
    setBusy(o.user_id)
    try {
      if (what === 'revoke') await api.verifyOfficer(o.user_id, false)
      else await api.verifyOfficer(o.user_id, true, !o.supervisor)
      say(t(what === 'revoke' ? 'offRevokedToast' : o.supervisor ? 'offRankRemovedToast' : 'offRankGrantedToast', { name: o.name }))
      reload()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const takeOff = async (o: RosterOfficer, district: string) => {
    if (!window.confirm(t('offRemoveDistrictConfirm', { name: o.name, district }))) return
    setBusy(o.user_id)
    try {
      await api.removeDistrict(o.user_id, district)
      say(t('offRemovedDistrictToast', { name: o.name, district }))
      reload()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight"><Users className="w-4 h-4 text-leaf" /> {t('offRoster')}</h2>
      <p className="text-[13px] text-soil-dark/70 mt-0.5">{t('offRosterSub')}</p>
      {error && <div className="mt-3"><OError error={error} onRetry={reload} /></div>}
      {!rows ? !error && <div className="mt-4"><PanelBone rows={4} /></div>
        : rows.length === 0 ? <p className="mt-4 text-sm text-soil-dark/70">{t('offNoOfficersHere')}</p> : (
          <ul className="mt-4 divide-y divide-soil-dark/10">
            {rows.map((o) => (
              <li key={o.user_id} className="py-3 flex flex-wrap items-center gap-3">
                <span className="flex-1 min-w-0">
                  <span className="flex flex-wrap items-center gap-2 text-sm font-medium">
                    {o.name}
                    {o.supervisor && <Pill tone="dark" className="!py-0.5">{t('offSupervisor')}</Pill>}
                    {o.is_me && <Pill className="!py-0.5">{t('offYou')}</Pill>}
                  </span>
                  <span className="block text-[13px] text-soil-dark/70">
                    {o.designation.replace(/_/g, ' ')}{o.organisation ? ` · ${o.organisation}` : ''}
                    {o.districts.length > 0 ? ` · ${o.districts.slice(0, 3).join(', ')}${o.districts.length > 3 ? ` +${o.districts.length - 3}` : ''}` : ''}
                  </span>
                  {!readOnly && o.may_remove.length > 0 && (
                    <span className="mt-1.5 flex flex-wrap gap-2">
                      {o.may_remove.map((d) => (
                        <button key={d} onClick={() => void takeOff(o, d)} disabled={busy === o.user_id}
                          aria-label={t('offRemoveDistrict', { name: o.name, district: d })}
                          title={t('offRemoveDistrict', { name: o.name, district: d })}
                          className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-3.5 text-[13px] font-medium text-[#9a2f17] ring-1 ring-[#b5381c]/30 hover:bg-[#fdf0ed] disabled:opacity-60">
                          {d} <X className="w-3.5 h-3.5" />
                        </button>
                      ))}
                    </span>
                  )}
                </span>
                {readOnly ? null : o.may_change ? (
                  <span className="flex flex-wrap gap-2">
                    <button onClick={() => void change(o, 'rank')} disabled={busy === o.user_id}
                      className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-soil-dark/85 ring-1 ring-soil-dark/15 hover:bg-[#f8f6f0] disabled:opacity-60">
                      {busy === o.user_id ? <Loader2 className="w-4 h-4 animate-spin" /> : <Crown className="w-4 h-4" />}
                      {o.supervisor ? t('offRemoveRank') : t('offGrantRank')}
                    </button>
                    <button onClick={() => void change(o, 'revoke')} disabled={busy === o.user_id}
                      className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-white px-4 text-[14px] font-semibold text-[#9a2f17] ring-1 ring-[#b5381c]/30 hover:bg-[#fdf0ed] disabled:opacity-60">
                      <ShieldOff className="w-4 h-4" /> {t('offRevoke')}
                    </button>
                  </span>
                ) : (
                  <span className="text-[13px] text-soil-dark/65">{o.is_me ? t('offNotOwnAccount') : t('offOutsideYourDistricts')}</span>
                )}
              </li>
            ))}
          </ul>
        )}
    </Card>
  )
}

/** Putting an officer who works elsewhere onto one of this supervisor's
 *  districts. Nobody adds a district to their own record, so this is where a
 *  patch grows. By sign-in email, because an officer who does not cover this
 *  district yet is not on the list above. */
function AddToDistrict({ districts, onDone }: { districts: string[]; onDone: () => void }) {
  const { t } = useOT()
  const { say, complain } = useToast()
  const [email, setEmail] = useState('')
  const [picked, setPicked] = useState(districts[0])
  const [busy, setBusy] = useState(false)

  const add = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      const r = await api.grantDistricts(email.trim(), [picked])
      say(t('offAddedDistrictToast', { name: r.name, district: picked }))
      setEmail('')
      onDone()
    } catch (err) {
      complain(err instanceof ApiError && err.status === 404 ? t('offNoSuchOfficer') : (err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const box = 'min-h-[44px] rounded-2xl bg-white px-3.5 text-[14px] ring-1 ring-soil-dark/10 focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]'
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight"><MapPinned className="w-4 h-4 text-leaf" /> {t('offAddDistrictTitle')}</h2>
      <p className="text-[13px] text-soil-dark/70 mt-0.5">{t('offAddDistrictSub')}</p>
      <form onSubmit={(e) => void add(e)} className="mt-4 flex flex-wrap gap-2">
        <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)}
          aria-label={t('offSignInEmail')} placeholder={t('offSignInEmail')} className={`${box} min-w-0 flex-1 basis-60`} />
        {districts.length > 1 && (
          <select value={picked} onChange={(e) => setPicked(e.target.value)} aria-label={t('offDistrict')} className={box}>
            {districts.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        )}
        <button type="submit" disabled={busy || !email.trim()}
          className="flex min-h-[44px] items-center gap-1.5 rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-white disabled:opacity-60">
          {busy && <Loader2 className="w-4 h-4 animate-spin" />} {t('offAddDistrictTo', { district: picked })}
        </button>
      </form>
    </Card>
  )
}

/** What each desk actually cleared. Agreement is not a mark out of ten — an
 *  officer only ever sees what the gate was unsure about — but a desk that
 *  agrees with everything, or with nothing, is worth a conversation. */
function Performance() {
  const { t } = useOT()
  const rows = useAsync(() => api.performance(), [])
  if (!rows.data) return <PanelBone rows={4} />
  const working = rows.data.filter((r) => r.resolved > 0)
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="text-[18px] font-semibold tracking-tight">{t('offDesksDoing')}</h2>
      {working.length === 0 ? (
        <p className="mt-3 text-sm text-soil-dark/70">{t('offNothingResolved')}</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-[13px] text-soil-dark/70">
              <tr className="border-b border-soil-dark/10">
                <th className="py-2 pr-3 font-medium">{t('offOfficer')}</th>
                <th className="py-2 pr-3 font-medium text-right">{t('offResolved')}</th>
                <th className="py-2 pr-3 font-medium text-right">{t('offMedianWait')}</th>
                <th className="py-2 font-medium text-right">{t('offAgreedWithModel')}</th>
              </tr>
            </thead>
            <tbody>
              {working.map((r) => (
                <tr key={r.user_id} className="border-b border-soil-dark/10">
                  <td className="py-2 pr-3">{r.name}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{r.resolved}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {r.median_hours == null ? '—'
                      : r.median_hours < 48 ? t('offHoursShort', { n: r.median_hours }) : t('offDaysShort', { n: Math.round(r.median_hours / 24) })}
                  </td>
                  <td className="py-2 text-right tabular-nums">
                    {r.agreement == null ? '—' : t('offPctOf', { pct: pct(r.agreement), n: r.agreed + r.corrected })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

/** The office's own record: who verified whom, who moved what, what was sent. */
function TheRecord() {
  const { t, lang } = useOT()
  const rows = useAsync(() => api.officeActions(), [])
  if (!rows.data) return <PanelBone rows={4} />
  const action = (a: string) => (t(`offAct_${a}`) === `offAct_${a}` ? a.replace(/_/g, ' ') : t(`offAct_${a}`))
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="text-[18px] font-semibold tracking-tight">{t('offRecordTitle')}</h2>
      <p className="text-[13px] text-soil-dark/70 mt-0.5">{t('offRecordSub')}</p>
      {rows.data.length === 0 ? (
        <p className="mt-3 text-sm text-soil-dark/70">{t('offNothingDone')}</p>
      ) : (
        <ul className="mt-3 divide-y divide-soil-dark/10 max-h-72 overflow-y-auto">
          {rows.data.map((a) => (
            <li key={a.id} className="py-2 flex items-center justify-between gap-3 text-sm">
              <span className="min-w-0">
                <span className="font-medium">{a.actor}</span>{' '}
                <span className="text-soil-dark/70">{action(a.action)}</span>
                {a.subject && <span className="text-soil-dark/70"> · {a.subject}{a.subject_id ? ` #${a.subject_id}` : ''}</span>}
              </span>
              <span className="text-[12px] text-soil-dark/70 shrink-0">
                {a.at ? new Date(a.at).toLocaleString(`${lang}-IN`, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}
