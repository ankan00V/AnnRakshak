// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { BellRing, Eye, ShieldCheck } from 'lucide-react'
import { api } from '../../api/client'
import { useAuth } from '../../auth/AuthContext'
import { useAsync } from '../../lib/hooks'
import { disableOfficerPush, enableOfficerPush, officerPushState, type PushState } from '../../lib/push'
import { Card, Pill } from '../../ui/kit'
import { Field, Fixed, ProfileCard, SaveBar, input, useProfileSave } from '../../ui/ProfileForm'
import { MAIN, SIDE, SPLIT } from '../../ui/layout'
import { PageHead } from '../panels'
import DevicesCard from '../DevicesCard'
import { useOT } from '../lang'
import { MultiSelect } from '../../auth/parts'

/** The officer's own record.
 *
 *  Sign-up asks a page of questions — the post, the office, who they report to,
 *  the districts and crops they cover — and until now none of it could be read
 *  back, let alone corrected when a patch changed. What the district office
 *  checked them against is shown but not editable: an officer who could
 *  rewrite their employee ID, verify themselves or promote themselves to
 *  supervisor would be a way around verification, not a profile.
 */
export default function Profile() {
  const { me } = useAuth()
  const { t, lang } = useOT()
  const options = useAsync(() => api.authOptions(lang), [lang])
  const { save, busy, done, error } = useProfileSave()
  const p = me?.profile
  // The demo officer is one record every visitor shares, so it is shown and not
  // offered for editing; the server refuses the write either way.
  const shared = !!me?.is_demo

  const [org, setOrg] = useState(p?.organisation ?? '')
  const [years, setYears] = useState(String(p?.experience_years ?? ''))
  const [address, setAddress] = useState(p?.office_address ?? '')
  const [block, setBlock] = useState(p?.block ?? '')
  const [pincode, setPincode] = useState(p?.pincode ?? '')
  const [phone, setPhone] = useState(p?.office_phone ?? '')
  const [districts, setDistricts] = useState<string[]>(p?.districts ?? [])
  const [crops, setCrops] = useState<string[]>(p?.crops ?? [])
  const [specialities, setSpecialities] = useState<string[]>(p?.specialities ?? [])
  const [specialityOther, setSpecialityOther] = useState(p?.speciality_other ?? '')
  const otherMissing = specialities.includes('other') && specialityOther.trim().length < 2

  // Which districts this officer may put on their own record. Taking one on
  // is reach — a case from that district gets routed to them, carrying a
  // farmer's name, their village and photographs of their field — so nobody
  // widens their own patch here, a supervisor included: the supervisor who
  // covers a district adds an officer to it (Officers). One may be dropped.
  // The server refuses the rest either way; this is so the screen does not
  // offer what it knows will be refused.
  const choices = p?.districts ?? []
  const toggle = (list: string[], set: (v: string[]) => void, id: string) =>
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

  // The record stores the department's id; the office's own name for it comes
  // back with the sign-up options, and a slug is not what anybody calls their
  // service.
  const departmentName = (options.data?.departments ?? []).find((d) => d.id === p?.department)?.name
    ?? p?.department

  const chip = (on: boolean) =>
    `rounded-full px-3 py-1.5 text-[13px] font-medium border transition-colors ${
      on ? 'bg-[#1d4a2c] text-white border-leaf-deep' : 'bg-white border-soil-dark/15 text-soil-dark/70'}`

  return (
    <>
      <PageHead title={t('offYourRecord')} purpose={t('offYourRecordPurpose')} />

      <div className={`gap-5 ${SPLIT}`}>
        <fieldset disabled={shared} className={`${MAIN} m-0 min-w-0 space-y-5 border-0 p-0`}>
          {shared && (
            <Card className="p-5 bg-ochre/[0.07] border-ochre/30">
              <p className="flex items-center gap-2 text-sm font-semibold">
                <Eye className="w-4 h-4 text-ochre" /> {t('offSharedDemoRecord')}
              </p>
              <p className="mt-2 text-sm text-soil-dark/75">{t('offSharedDemoRecordSub')}</p>
              <Link to="/signup/expert"
                className="mt-4 inline-flex items-center min-h-[46px] px-5 rounded-full bg-leaf-deep text-cream text-sm font-semibold">
                {t('offRegisterOfficer')}
              </Link>
            </Card>
          )}
          <ProfileCard title={t('offYourPost')}>
            <Field label={t('offOrganisation')}>
              <input className={input} value={org} onChange={(e) => setOrg(e.target.value)} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={t('offYearsExperience')}>
                <input className={input} type="number" min="0" max="60" value={years}
                  onChange={(e) => setYears(e.target.value)} />
              </Field>
              <Field label={t('offOfficePhone')}>
                <input className={input} value={phone} onChange={(e) => setPhone(e.target.value)} />
              </Field>
            </div>
            <Field label={t('offOfficeAddress')}>
              <input className={input} value={address} onChange={(e) => setAddress(e.target.value)} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={t('offBlock')}>
                <input className={input} value={block} onChange={(e) => setBlock(e.target.value)} />
              </Field>
              <Field label={t('offPincode')}>
                <input className={input} maxLength={6} value={pincode} onChange={(e) => setPincode(e.target.value)} />
              </Field>
            </div>
          </ProfileCard>

          <ProfileCard title={t('offWhatYouCover')}
            sub={`${t('offCoverSub')} ${t('offCoverSubOfficer')}`}>
            <div className="flex flex-wrap gap-1.5">
              {choices.map((d) => (
                <button key={d} type="button" onClick={() => toggle(districts, setDistricts, d)}
                  className={chip(districts.includes(d))}>{d}</button>
              ))}
            </div>
            <p className="text-[12px] font-medium text-soil-dark/70 pt-1">{t('offCropsYouAdvise')}</p>
            <div className="flex flex-wrap gap-1.5">
              {(options.data?.crops ?? []).map((c) => (
                <button key={c.id} type="button" onClick={() => toggle(crops, setCrops, c.id)}
                  className={chip(crops.includes(c.id))}>{c.name}</button>
              ))}
            </div>
            <p id="my-specialities" className="text-[13px] font-medium text-soil-dark/70 pt-1">{t('offYourSpecialities')}</p>
            <MultiSelect aria-labelledby="my-specialities" value={specialities} onChange={setSpecialities}
              placeholder={t('authPickSpecialities')}
              options={(options.data?.specialities ?? []).map((x) => ({ id: x.id, label: x.name }))} />
            {specialities.includes('other') && (
              <Field label={t('authSpecialityOther')}>
                <input className={input} value={specialityOther} maxLength={120}
                  onChange={(e) => setSpecialityOther(e.target.value)} />
              </Field>
            )}
          </ProfileCard>

          {!shared && (
            <SaveBar busy={busy} disabled={otherMissing} done={done} error={error} label={t('offSaveRecord')} savedLabel={t('saved')}
              onSave={() => save({
                organisation: org.trim(), office_address: address.trim(), block: block.trim(),
                pincode: pincode.trim(), office_phone: phone.trim(),
                experience_years: years === '' ? undefined : Number(years),
                districts, crops, specialities, speciality_other: specialityOther.trim() || null,
              })} />
          )}
        </fieldset>

        <aside className={`${SIDE} space-y-5`}>
          <CaseAlerts />
          <Card className="p-5 lg:p-6 space-y-2">
            <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
              <ShieldCheck className="w-4 h-4 text-leaf" /> {t('offCheckedByOffice')}
            </h2>
            <p className="text-[13px] text-soil-dark/70">{t('offCheckedByOfficeSub')}</p>
            <div className="flex flex-wrap gap-1.5 pt-1">
              <Pill tone={p?.verified ? 'leaf' : 'ochre'}>{p?.verified ? t('offVerified') : t('offAwaitingVerification')}</Pill>
              {p?.supervisor && <Pill tone="dark">{t('offSupervisor')}</Pill>}
            </div>
            <div className="space-y-2 pt-1">
              <Fixed label={t('offName')} value={[p?.salutation_name, me?.name].filter(Boolean).join(' ')} />
              <Fixed label={t('offPost')} value={p?.designation_name} />
              <Fixed label={t('offEmployeeId')} value={p?.employee_id} />
              <Fixed label={t('authQualification')} value={p?.qualification_name ?? p?.qualification} />
              <Fixed label={t('offDepartment')} value={departmentName} />
              <Fixed label={t('offReportsTo')} value={[p?.reporting_name, p?.reporting_designation].filter(Boolean).join(' · ')} />
              <Fixed label={t('offSignInEmail')} value={me?.email} />
            </div>
          </Card>
          <DevicesCard shared={shared} />
        </aside>
      </div>
    </>
  )
}

/** Whether this browser is told when a case reaches the officer's desk. Email
 *  goes whatever this says; this is the phone or desktop notification, which
 *  is the one that is seen while the queue is closed. */
function CaseAlerts() {
  const { t } = useOT()
  const [state, setState] = useState<PushState | 'busy'>('busy')
  const [tested, setTested] = useState<string | null>(null)
  useEffect(() => { void officerPushState().then(setState) }, [])

  const flip = async () => {
    const was = state
    setState('busy')
    setState(await (was === 'on' ? disableOfficerPush() : enableOfficerPush()).catch(() => was))
  }
  const test = async () => {
    const r = await api.officerPushTest().catch(() => null)
    setTested(t(r && r.sent > 0 ? 'offPushTestSent' : 'offPushTestFailed'))
  }

  const line = state === 'busy' ? '…' : t(`offPush_${state}`)

  return (
    <Card className="p-5 lg:p-6 space-y-2">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
        <BellRing className="w-4 h-4 text-leaf" /> {t('offCaseAlerts')}
      </h2>
      <p className="text-[13px] text-soil-dark/70">{line}</p>
      <div className="flex flex-wrap gap-2 pt-1">
        {(state === 'on' || state === 'off') && (
          <button type="button" onClick={() => void flip()}
            className="rounded-full bg-[#1d4a2c] px-4 py-2 text-[13px] font-semibold text-white">
            {t(state === 'on' ? 'offPushTurnOff' : 'offPushTurnOn')}
          </button>
        )}
        {state === 'on' && (
          <button type="button" onClick={() => void test()}
            className="rounded-full border border-soil-dark/15 bg-white px-4 py-2 text-[13px] font-medium">
            {t('offPushSendTest')}
          </button>
        )}
      </div>
      {tested && <p className="text-[12px] text-soil-dark/70">{tested}</p>}
    </Card>
  )
}
