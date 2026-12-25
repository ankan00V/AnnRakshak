// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ShieldCheck } from 'lucide-react'
import { ApiError, api } from '../api/client'
import type { Lang } from '../api/types'
import { useFarmer } from '../farmer/FarmerContext'
import { LANGS } from '../lib/i18n'
import { useAsync } from '../lib/hooks'
import { Bone, Card, ErrorBox, Loading } from '../ui/kit'
import { useAuth } from './AuthContext'
import { emailOk, nameOk, phoneOk } from './helpers'
import { Actions, Chips, CodePanel, DualList, Field, FormCard, Input, MultiSelect, Primary, Secondary, Select, Steps, TrustDevice } from './parts'
import { usePublishDraft } from './progress'
import { useHumanCheck } from './humanCheck'
import { deviceId } from './device'
import { noteTrusted } from './trusted'
import { isoDay } from '../lib/dates'

/** What an expert is asked, and why: it decides which cases reach them and
 *  whether their verdicts can be trusted. Their post and credentials (the
 *  district office verifies them — a verdict reaches farmers and retrains the
 *  model), and their coverage: districts, crops, specialities and the
 *  languages they can answer a farmer in. */
export default function SignupExpert() {
  const { lang, t } = useFarmer()
  const { signIn } = useAuth()
  const options = useAsync(() => api.authOptions(lang), [lang])
  const [step, setStep] = useState(0)
  const [f, setF] = useState({
    salutation: '', name: '', email: '', phone: '',
    designation: 'kvk_scientist', department: 'state_agri', organisation: '', employeeId: '',
    qualification: 'msc_agri', qualificationOther: '', specialityOther: '',
    experience: '', joinedService: '', postedSince: '',
    officeAddress: '', block: '', pincode: '', officePhone: '',
    reportingName: '', reportingDesignation: '', reportingContact: '', declaration: false,
    state: '', districts: [] as string[], crops: [] as string[], specialities: [] as string[],
    languages: ['mr', 'hi', 'en'] as Lang[],
  })
  const [touched, setTouched] = useState(false)
  const [checking, setChecking] = useState(false)
  /** An identifier the server says is already on an account. Held per field so
   *  the complaint can sit under the box it belongs to. */
  const [taken, setTaken] = useState<{ field: string; message: string } | null>(null)
  const human = useHumanCheck(lang)   // one token per code asked for, Resend included
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => {
    // Editing the field that was rejected clears the rejection; leaving it
    // there under a number the person has just corrected reads as a dead form.
    if (taken?.field === k) setTaken(null)
    setF((x) => ({ ...x, [k]: v }))
  }

  const bad = {
    salutation: f.salutation === '',
    name: f.name.trim().length < 2 || !nameOk(f.name),
    email: !emailOk(f.email),
    phone: !phoneOk(f.phone),
    organisation: f.organisation.trim().length < 2,
    employeeId: f.employeeId.trim().length < 2,
    experience: !(f.experience !== '' && Number(f.experience) >= 0 && Number(f.experience) <= 60),
    officeAddress: f.officeAddress.trim().length < 4,
    pincode: !/^[1-9][0-9]{5}$/.test(f.pincode.trim()),
    reportingName: f.reportingName.trim().length < 2,
    reportingDesignation: f.reportingDesignation.trim().length < 2,
    reportingContact: f.reportingContact.trim().length < 5,
    declaration: !f.declaration,
    districts: f.districts.length === 0,
    crops: f.crops.length === 0,
    specialities: f.specialities.length === 0,
    // "Other" is a promise to say what, in words a district office can check.
    qualificationOther: f.qualification === 'other' && f.qualificationOther.trim().length < 2,
    specialityOther: f.specialities.includes('other') && f.specialityOther.trim().length < 2,
    languages: f.languages.length === 0,
  }
  const stepOk = [
    !bad.salutation && !bad.name && !bad.email && !bad.phone,
    !bad.organisation && !bad.employeeId && !bad.experience && !bad.qualificationOther,
    // The office and the person who can vouch for them: this is what the
    // district office actually verifies against.
    !bad.officeAddress && !bad.pincode && !bad.reportingName && !bad.reportingDesignation
      && !bad.reportingContact,
    !bad.districts && !bad.crops && !bad.specialities && !bad.specialityOther && !bad.languages,
    !bad.declaration,
  ]
  const show = (k: keyof typeof bad) => touched && bad[k]

  /** Leaving a step. The first one also asks the server whether the email and
   *  the mobile number are free, because the only check used to live inside the
   *  request for a code: an address typed here came back rejected on the last
   *  step, naming a field three steps behind. A failed check does not block the
   *  form -- the sign-up itself is still the authority on a duplicate.
   *
   *  Where the "are you a person" box is on, the server answers this only
   *  behind it, and the box's token is good for one request, which the code
   *  needs. So the early check is skipped, and a duplicate comes back from
   *  the request for the code, reopening this step (sendCode below). */
  const next = async () => {
    setTouched(true)
    if (!stepOk[step]) return
    if (step === 0 && !options.data?.turnstile_sitekey) {
      setChecking(true)
      try {
        const r = await api.checkIdentifiers({ email: f.email.trim(), phone: f.phone, lang })
        if (!r.free && r.field && r.message) {
          setTaken({ field: r.field, message: r.message })
          return
        }
        setTaken(null)
      } catch {
        /* offline or rate-limited: carry on and let the sign-up decide */
      } finally {
        setChecking(false)
      }
    }
    setTouched(false)
    setStep((s) => s + 1)
    window.scrollTo(0, 0)
  }

  // The officer's browser (auth/device.ts): known from sign-up on, so a later
  // sign-in from another one is reported, and trusted for one tap if asked.
  const [device, setDevice] = useState<string | undefined>()
  const [trust, setTrust] = useState(false)
  useEffect(() => { void deviceId().then(setDevice) }, [])

  /** Ask for the code. Two sign-ups can still take the same number between the
   *  check above and this call, so if the server names a field, reopen the step
   *  that holds it with the complaint against the box, rather than reporting a
   *  mobile number on the screen that confirms an email address. */
  const sendCode = async () => {
    try {
      return await api.requestOtp({ role: 'expert', purpose: 'signup', email: f.email.trim(), phone: f.phone,
                                    lang, turnstile_token: human.spend(), device })
    } catch (e) {
      const err = e as ApiError
      if (err.status === 409 && (err.field === 'email' || err.field === 'phone')) {
        setTaken({ field: err.field, message: err.message })
        setStep(0)
        window.scrollTo(0, 0)
      }
      throw e
    }
  }

  const places = useAsync(() => api.places(), [], 'places')
  const inState = (places.data?.states.find((x) => x.name === f.state)?.districts ?? [])
    .map((d) => d.name).sort((a, b) => a.localeCompare(b))
  const titles = [t('authExpertStep1'), t('authExpertStep2'), t('authExpertStepOffice'),
                  t('authExpertStep3'), t('authFarmerStep4')]
  const o = options.data
  const name = (list: { id: string; name: string }[] | undefined, id: string) => list?.find((x) => x.id === id)?.name ?? id
  // How the officer is addressed: "Dr. S. Kale", once, whether or not they
  // also typed the title into their name (the server drops it there too).
  const title = f.salutation && o ? name(o.salutations, f.salutation) : ''
  const bare = title && f.name.trim().toLowerCase().startsWith(`${title.toLowerCase()} `) ? f.name.trim().slice(title.length).trim() : f.name.trim()
  const fullName = [title, bare].filter(Boolean).join(' ')
  const qualificationName = f.qualification === 'other' ? f.qualificationOther.trim() : o ? name(o.qualifications, f.qualification) : ''
  const specialityNames = f.specialities.map((x) => (x === 'other' ? f.specialityOther.trim() : o ? name(o.specialities, x) : x)).filter(Boolean)

  // The profile the phone beside the form shows, as it stands.
  usePublishDraft({
    role: 'expert', name: fullName, phone: f.phone, place: f.state, fields: [],
    post: [o ? name(o.designations, f.designation) : '', f.organisation.trim()].filter(Boolean).join(' · '),
    covers: f.districts,
    crops: f.crops.map((c) => (o ? name(o.crops, c) : c)),
  })

  if (options.error) return <ErrorBox offlineLabel={t('offline')} error={options.error} onRetry={options.reload} retryLabel={t('retry')} />
  if (!o) {
    return (
      <FormCard>
      <Loading label={t('loading')}>
        <Bone className="h-2 w-full rounded-full" />
        <div className="mt-5 space-y-4">
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="space-y-2">
              <Bone className="h-3 w-24 rounded-full" />
              <Bone className="h-12 w-full rounded-xl" />
            </div>
          ))}
          <Bone className="h-12 w-full rounded-full" />
        </div>
      </Loading>
      </FormCard>
    )
  }

  return (
    <div>
      <FormCard>
      <Steps step={step} titles={titles} />

      {step === 0 && (
        <div className="space-y-4">
          <div className="space-y-4 lg:space-y-0 lg:grid lg:grid-cols-2 lg:gap-4 lg:items-start">
            <div className="grid grid-cols-[7.5rem_minmax(0,1fr)] gap-2 items-start">
              <Field label={t('authSalutation')} error={show('salutation') && t('authPickOne')}>
                {(aria) => (
                  <Select {...aria} value={f.salutation} onChange={(v) => set('salutation', v)} invalid={show('salutation')}>
                    <option value="" disabled>{t('authChoose')}</option>
                    {(o.salutations ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                  </Select>
                )}
              </Field>
              <Field label={t('authName')} error={show('name') && t(f.name.trim().length < 2 ? 'authFixField' : 'authLettersOnly')}>
                <Input value={f.name} onChange={(e) => set('name', e.target.value)} autoComplete="name"
                  placeholder="S. Kale" invalid={show('name')} />
              </Field>
            </div>
            <Field label={t('authMobile')} hint={t('authExpertMobileHint')}
              error={(show('phone') && t('authBadPhone')) || (taken?.field === 'phone' ? taken.message : false)}>
              {(aria) => (
              <div className="flex gap-2">
                <span className="min-h-[48px] px-3 rounded-xl border border-soil-dark/20 bg-cream flex items-center text-[15px] text-soil-dark/70">+91</span>
                <Input {...aria} value={f.phone} onChange={(e) => set('phone', e.target.value)} type="tel" inputMode="numeric"
                  autoComplete="tel-national" maxLength={14} placeholder="98XXXXXXXX" invalid={show('phone') || taken?.field === 'phone'} />
              </div>
              )}
            </Field>
          </div>
          <Field label={t('authWorkEmail')} hint={t('authWorkEmailHint')}
            error={(show('email') && t('authBadEmail')) || (taken?.field === 'email' ? taken.message : false)}>
            <Input value={f.email} onChange={(e) => set('email', e.target.value)} type="email" autoComplete="email"
              placeholder="name@kvk.org.in" invalid={show('email') || taken?.field === 'email'} />
          </Field>
        </div>
      )}

      {step === 1 && (
        <div className="space-y-4">
          <Field label={t('authDesignation')}>
            <Select value={f.designation} onChange={(v) => set('designation', v)}>
              {o.designations.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
          <Field label={t('authOrganisation')} hint={t('authOrganisationHint')} error={show('organisation') && t('authFixField')}>
            <Input value={f.organisation} onChange={(e) => set('organisation', e.target.value)} autoComplete="organization"
              invalid={show('organisation')} />
          </Field>
          <div className="grid grid-cols-2 gap-3 lg:gap-4">
            <Field label={t('authEmployeeId')} error={show('employeeId') && t('authFixField')}>
              <Input value={f.employeeId} onChange={(e) => set('employeeId', e.target.value)} invalid={show('employeeId')} />
            </Field>
            <Field label={t('authExperience')} error={show('experience') && t('authFixField')}>
              <Input value={f.experience} onChange={(e) => set('experience', e.target.value)} type="number"
                inputMode="numeric" min="0" max="60" invalid={show('experience')} />
            </Field>
          </div>
          <Field label={t('authQualification')}>
            <Select value={f.qualification} onChange={(v) => set('qualification', v)}>
              {/* Grouped by level, the way a degree is asked for on a
                  government form; "Other" last, on its own. */}
              {[...new Set(o.qualifications.map((q) => q.group ?? ''))].map((g) => {
                const opts = o.qualifications.filter((q) => (q.group ?? '') === g)
                  .map((q) => <option key={q.id} value={q.id}>{q.name}</option>)
                return g ? <optgroup key={g} label={g}>{opts}</optgroup> : opts
              })}
            </Select>
          </Field>
          {f.qualification === 'other' && (
            <Field label={t('authQualificationOther')} hint={t('authQualificationOtherHint')}
              error={show('qualificationOther') && t('authFixField')}>
              <Input value={f.qualificationOther} onChange={(e) => set('qualificationOther', e.target.value)}
                maxLength={120} autoFocus invalid={show('qualificationOther')} />
            </Field>
          )}
          <Field label={t('authDepartment')}>
            <Select value={f.department} onChange={(v) => set('department', v)}>
              {(o.departments ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-3 lg:gap-4">
            <Field label={t('authJoinedService')}>
              <Input value={f.joinedService} onChange={(e) => set('joinedService', e.target.value)}
                type="date" max={isoDay()} />
            </Field>
            <Field label={t('authPostedSince')}>
              <Input value={f.postedSince} onChange={(e) => set('postedSince', e.target.value)}
                type="date" max={isoDay()} />
            </Field>
          </div>
        </div>
      )}

      {/* The office, and the person a district can ring. Verification used to
          rest on a name and an employee ID; this is what it rests on now. */}
      {step === 2 && (
        <div className="space-y-4">
          <Field label={t('authOfficeAddress')} error={show('officeAddress') && t('authFixField')}>
            <Input value={f.officeAddress} onChange={(e) => set('officeAddress', e.target.value)}
              autoComplete="street-address" invalid={show('officeAddress')} />
          </Field>
          <div className="grid grid-cols-2 gap-3 lg:gap-4">
            <Field label={t('authBlock')}>
              <Input value={f.block} onChange={(e) => set('block', e.target.value)} />
            </Field>
            <Field label={t('authPincode')} error={show('pincode') && t('authFixField')}>
              <Input value={f.pincode} onChange={(e) => set('pincode', e.target.value)}
                inputMode="numeric" maxLength={6} invalid={show('pincode')} />
            </Field>
          </div>
          <Field label={t('authOfficePhone')}>
            <Input value={f.officePhone} onChange={(e) => set('officePhone', e.target.value)}
              inputMode="tel" autoComplete="tel" />
          </Field>

          <Field group label={t('authReporting')} hint={t('authReportingHint')}>
            <div className="space-y-3">
              <Field label={t('authReportingName')} error={show('reportingName') && t('authFixField')}>
                <Input value={f.reportingName} onChange={(e) => set('reportingName', e.target.value)}
                  invalid={show('reportingName')} />
              </Field>
              <div className="grid grid-cols-2 gap-3 lg:gap-4">
                <Field label={t('authReportingDesignation')} error={show('reportingDesignation') && t('authFixField')}>
                  <Input value={f.reportingDesignation} onChange={(e) => set('reportingDesignation', e.target.value)}
                    invalid={show('reportingDesignation')} />
                </Field>
                <Field label={t('authReportingContact')} error={show('reportingContact') && t('authFixField')}>
                  <Input value={f.reportingContact} onChange={(e) => set('reportingContact', e.target.value)}
                    invalid={show('reportingContact')} />
                </Field>
              </div>
            </div>
          </Field>
        </div>
      )}

      {step === 3 && (
        <div className="space-y-5">
          <Field label={t('authState')}>
            <Select value={f.state} onChange={(v) => set('state', v)}>
              <option value="">{t('authPickState')}</option>
              {(places.data?.states ?? []).map((x) => <option key={x.name}>{x.name}</option>)}
            </Select>
          </Field>
          <Field group label={t('authDistricts')} hint={t('authDistrictsHint')}
            error={show('districts') && t('authPickOne')}>
            {/* No state, no districts to show. Rendering the search box and an
                empty list made this step look broken: a page of place names
                with nothing to press and no reason given. */}
            {!f.state ? (
              <p className="rounded-xl border border-dashed border-soil-dark/20 bg-white/60 px-3 py-4 text-[13px] text-soil-dark/65">
                {t('authPickStateFirst')}
              </p>
            ) : (
              <DualList all={inState} value={f.districts} onChange={(v) => set('districts', v)}
                invalid={show('districts')}
                labels={{ from: f.state, picked: t('authDistrictsPicked'), search: t('authSearch'),
                          addAll: t('authSelectAll'), clear: t('authClear'), noMatch: t('authNoDistrictMatch'),
                          none: t('authDistrictsNone') }} />
            )}
          </Field>
          <Field group label={t('authCrops')} error={show('crops') && t('authPickOne')}>
            <Chips multi columns={2} wide={4} value={f.crops} onChange={(v) => set('crops', v)}
              options={o.crops.map((c) => ({ id: c.id, label: c.name }))} />
          </Field>
          <Field group label={t('authSpecialities')} error={show('specialities') && t('authPickOne')}>
            {(aria) => (
              <MultiSelect {...aria} value={f.specialities} onChange={(v) => set('specialities', v)}
                placeholder={t('authPickSpecialities')} invalid={show('specialities')}
                options={o.specialities.map((x) => ({ id: x.id, label: x.name }))} />
            )}
          </Field>
          {f.specialities.includes('other') && (
            <Field label={t('authSpecialityOther')} error={show('specialityOther') && t('authFixField')}>
              <Input value={f.specialityOther} onChange={(e) => set('specialityOther', e.target.value)}
                maxLength={120} invalid={show('specialityOther')} />
            </Field>
          )}
          <Field group label={t('authLanguages')} error={show('languages') && t('authPickOne')}>
            <Chips multi value={f.languages} onChange={(v) => set('languages', v)}
              options={LANGS.map((l) => ({ id: l.code, label: l.label }))} />
          </Field>
        </div>
      )}

      {step === 4 && (
        <div className="space-y-4">
          <Card className="p-4">
            <p className="text-[13px] uppercase tracking-wider text-soil-dark/75 font-semibold mb-2">{t('authReview')}</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13px]">
              <dt className="text-soil-dark/75">{t('authName')}</dt><dd className="font-medium">{fullName}</dd>
              <dt className="text-soil-dark/75">{t('authWorkEmail')}</dt><dd className="break-all">{f.email.trim()}</dd>
              <dt className="text-soil-dark/75">{t('authDesignation')}</dt>
              <dd>{name(o.designations, f.designation)} · {f.organisation}</dd>
              <dt className="text-soil-dark/75">{t('authEmployeeId')}</dt>
              <dd>{f.employeeId} · {qualificationName}</dd>
              <dt className="text-soil-dark/75">{t('authExperience')}</dt><dd>{f.experience}</dd>
              <dt className="text-soil-dark/75">{t('authDistricts')}</dt>
              <dd>{f.districts.length > 4 ? `${f.districts.slice(0, 4).join(', ')} +${f.districts.length - 4}` : f.districts.join(', ')}</dd>
              <dt className="text-soil-dark/75">{t('authCrops')}</dt>
              <dd>{f.crops.map((c) => name(o.crops, c)).join(', ')}</dd>
              <dt className="text-soil-dark/75">{t('authSpecialities')}</dt>
              <dd>{specialityNames.join(', ')}</dd>
              <dt className="text-soil-dark/75">{t('authOfficeAddress')}</dt>
              <dd>{[f.officeAddress, f.block, f.pincode].filter(Boolean).join(', ')}</dd>
              <dt className="text-soil-dark/75">{t('authReporting')}</dt>
              <dd>{f.reportingName} · {f.reportingDesignation}</dd>
            </dl>
            <button type="button" onClick={() => setStep(0)} className="mt-3 text-[13px] text-leaf-deep font-medium">
              {t('authChange')}
            </button>
          </Card>
          <div className="flex gap-3 items-start rounded-2xl bg-sky-50 text-sky-900 p-3">
            <ShieldCheck className="w-5 h-5 shrink-0 mt-0.5" />
            <p className="text-[13px] leading-snug">{t('authVerifyNote')}</p>
          </div>

          {/* Put your name to it. An officer is asking to read other people's
              fields; this is the sentence they are held to. */}
          <Card className="p-4">
            <p className="text-[13px] uppercase tracking-wider text-soil-dark/75 font-semibold">
              {t('authDeclarationTitle')}
            </p>
            <p className="mt-1.5 text-[13px] leading-snug text-soil-dark/80">{t('authDeclaration')}</p>
            <label className="mt-3 flex items-start gap-2.5 text-[13px] font-medium cursor-pointer">
              <input type="checkbox" checked={f.declaration} className="mt-0.5 w-4 h-4 accent-[#1f3d2b]"
                onChange={(e) => set('declaration', e.target.checked)} />
              {t('authDeclarationAgree')}
            </label>
            {show('declaration') && (
              <p className="mt-1.5 text-[13px] text-ember">{t('authPickOne')}</p>
            )}
          </Card>
          {human.box}
          <CodePanel
            blocked={!f.declaration || human.waiting}
            sendLabel={t('authSendCodeTo').replace('{to}', f.email.trim())}
            request={() => sendCode()}
            verify={async (challenge_id, code) => {
              const me = await api.signupExpert({
                challenge_id, code, name: f.name.trim(), salutation: f.salutation, phone: f.phone, lang, device,
                designation: f.designation, department: f.department,
                organisation: f.organisation.trim(), employee_id: f.employeeId.trim(),
                joined_service_on: f.joinedService || null, posted_since: f.postedSince || null,
                office_address: f.officeAddress.trim(), block: f.block.trim() || null,
                state: f.state, pincode: f.pincode.trim(),
                office_phone: f.officePhone.trim() || null,
                reporting_name: f.reportingName.trim(),
                reporting_designation: f.reportingDesignation.trim(),
                reporting_contact: f.reportingContact.trim(), declaration: f.declaration,
                qualification: f.qualification, experience_years: Number(f.experience),
                qualification_other: f.qualification === 'other' ? f.qualificationOther.trim() : null,
                speciality_other: f.specialities.includes('other') ? f.specialityOther.trim() : null,
                districts: f.districts, crops: f.crops, specialities: f.specialities, languages: f.languages,
              })
              // On top of a sign-up that has already happened: if it fails, they are still in.
              if (trust) {
                const browser = await deviceId()
                if (browser) await api.deviceTrust(browser, lang).then(() => noteTrusted('expert'), () => undefined)
              }
              signIn(me)
            }}
            submitLabel={t('authCreate')}
          />
          <TrustDevice checked={trust} onChange={setTrust} />
        </div>
      )}

      <Actions>
        {step > 0 && <Secondary onClick={() => setStep((s) => s - 1)}>{t('back')}</Secondary>}
        {step < 4 && <Primary onClick={next} busy={checking}>{t('authNext')}</Primary>}
      </Actions>
      </FormCard>

      <p className="mt-6 lg:mt-7 text-center text-sm text-soil-dark/70">
        {t('authHaveAccount')}{' '}
        <Link to="/login?role=expert" className="text-leaf-deep font-semibold underline underline-offset-2">{t('authLogin')}</Link>
      </p>
    </div>
  )
}
