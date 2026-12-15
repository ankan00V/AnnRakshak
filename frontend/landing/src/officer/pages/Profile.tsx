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
  const options = useAsync(() => api.authOptions('en'), [])
  const places = useAsync(() => api.places(), [], 'places')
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

  // Which districts this officer may put on their own record. Taking one on
  // is reach — a case from that district gets routed to them, carrying a
  // farmer's name, their village and photographs of their field — so only a
  // supervisor may widen a patch here; anyone else may drop one. The server
  // refuses the rest either way; this is so the screen does not offer what it
  // knows will be refused.
  const mine = p?.districts ?? []
  const inState = places.data?.states.find((s) => s.name === (p?.state ?? ''))?.districts ?? []
  const choices = p?.supervisor && inState.length ? inState.map((d) => d.name) : mine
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
      <PageHead title="Your record"
        purpose="What this office knows about you. The lines the district office checked are shown but not yours to change." />

      <div className={`gap-5 ${SPLIT}`}>
        <fieldset disabled={shared} className={`${MAIN} m-0 min-w-0 space-y-5 border-0 p-0`}>
          {shared && (
            <Card className="p-5 bg-ochre/[0.07] border-ochre/30">
              <p className="flex items-center gap-2 text-sm font-semibold">
                <Eye className="w-4 h-4 text-ochre" /> This is the shared demo record
              </p>
              <p className="mt-2 text-sm text-soil-dark/75">
                Everyone trying the console signs in to this same officer, so its details stay as they are.
                Register as an officer to keep a record of your own.
              </p>
              <Link to="/signup/expert"
                className="mt-4 inline-flex items-center min-h-[46px] px-5 rounded-full bg-leaf-deep text-cream text-sm font-semibold">
                Register as an officer
              </Link>
            </Card>
          )}
          <ProfileCard title="Your post">
            <Field label="Organisation / office">
              <input className={input} value={org} onChange={(e) => setOrg(e.target.value)} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Years of field experience">
                <input className={input} type="number" min="0" max="60" value={years}
                  onChange={(e) => setYears(e.target.value)} />
              </Field>
              <Field label="Office phone">
                <input className={input} value={phone} onChange={(e) => setPhone(e.target.value)} />
              </Field>
            </div>
            <Field label="Office address">
              <input className={input} value={address} onChange={(e) => setAddress(e.target.value)} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Block / taluka">
                <input className={input} value={block} onChange={(e) => setBlock(e.target.value)} />
              </Field>
              <Field label="PIN code">
                <input className={input} maxLength={6} value={pincode} onChange={(e) => setPincode(e.target.value)} />
              </Field>
            </div>
          </ProfileCard>

          <ProfileCard title="What you cover"
            sub={p?.supervisor
              ? 'New cases and outbreak alerts from these districts reach you first.'
              : 'New cases and outbreak alerts from these districts reach you first. The district office adds a district to your patch — you can drop one here.'}>
            <div className="flex flex-wrap gap-1.5">
              {choices.map((d) => (
                <button key={d} type="button" onClick={() => toggle(districts, setDistricts, d)}
                  className={chip(districts.includes(d))}>{d}</button>
              ))}
            </div>
            <p className="text-[12px] font-medium text-soil-dark/70 pt-1">Crops you advise on</p>
            <div className="flex flex-wrap gap-1.5">
              {(options.data?.crops ?? []).map((c) => (
                <button key={c.id} type="button" onClick={() => toggle(crops, setCrops, c.id)}
                  className={chip(crops.includes(c.id))}>{c.name}</button>
              ))}
            </div>
            <p className="text-[12px] font-medium text-soil-dark/70 pt-1">Your specialities</p>
            <div className="flex flex-wrap gap-1.5">
              {(options.data?.specialities ?? []).map((x) => (
                <button key={x.id} type="button" onClick={() => toggle(specialities, setSpecialities, x.id)}
                  className={chip(specialities.includes(x.id))}>{x.name}</button>
              ))}
            </div>
          </ProfileCard>

          {!shared && (
            <SaveBar busy={busy} done={done} error={error} label="Save my record"
              onSave={() => save({
                organisation: org.trim(), office_address: address.trim(), block: block.trim(),
                pincode: pincode.trim(), office_phone: phone.trim(),
                experience_years: years === '' ? undefined : Number(years),
                districts, crops, specialities,
              })} />
          )}
        </fieldset>

        <aside className={`${SIDE} space-y-5`}>
          <CaseAlerts />
          <Card className="p-5 lg:p-6 space-y-2">
            <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
              <ShieldCheck className="w-4 h-4 text-leaf" /> Checked by the office
            </h2>
            <p className="text-[13px] text-soil-dark/70">
              These were verified when you were let in, so they are not editable here. The district office
              can change them.
            </p>
            <div className="flex flex-wrap gap-1.5 pt-1">
              <Pill tone={p?.verified ? 'leaf' : 'ochre'}>{p?.verified ? 'Verified' : 'Awaiting verification'}</Pill>
              {p?.supervisor && <Pill tone="dark">Supervisor</Pill>}
            </div>
            <div className="space-y-2 pt-1">
              <Fixed label="Name" value={me?.name} />
              <Fixed label="Post" value={p?.designation_name} />
              <Fixed label="Employee / staff ID" value={p?.employee_id} />
              <Fixed label="Department" value={departmentName} />
              <Fixed label="Reports to" value={[p?.reporting_name, p?.reporting_designation].filter(Boolean).join(' · ')} />
              <Fixed label="Sign-in email" value={me?.email} />
            </div>
          </Card>
        </aside>
      </div>
    </>
  )
}

/** Whether this browser is told when a case reaches the officer's desk. Email
 *  goes whatever this says; this is the phone or desktop notification, which
 *  is the one that is seen while the queue is closed. */
function CaseAlerts() {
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
    setTested(r && r.sent > 0 ? 'Sent. It should show on this screen now.' : 'Could not reach this browser. Turn it off and on again.')
  }

  const line = {
    on: 'On in this browser. A new case, one that moved to you, and one about to leave you show here in office hours.',
    off: 'Off in this browser. You still get an email for each case.',
    blocked: 'Blocked in this browser\'s settings. Allow notifications for this site, then turn it on.',
    unsupported: 'This browser cannot show notifications. You still get an email for each case.',
    busy: '…',
  }[state]

  return (
    <Card className="p-5 lg:p-6 space-y-2">
      <h2 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight">
        <BellRing className="w-4 h-4 text-leaf" /> Case alerts
      </h2>
      <p className="text-[13px] text-soil-dark/70">{line}</p>
      <div className="flex flex-wrap gap-2 pt-1">
        {(state === 'on' || state === 'off') && (
          <button type="button" onClick={() => void flip()}
            className="rounded-full bg-[#1d4a2c] px-4 py-2 text-[13px] font-semibold text-white">
            {state === 'on' ? 'Turn off here' : 'Turn on here'}
          </button>
        )}
        {state === 'on' && (
          <button type="button" onClick={() => void test()}
            className="rounded-full border border-soil-dark/15 bg-white px-4 py-2 text-[13px] font-medium">
            Send a test
          </button>
        )}
      </div>
      {tested && <p className="text-[12px] text-soil-dark/70">{tested}</p>}
    </Card>
  )
}
