// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, Plus, X } from 'lucide-react'
import { api } from '../api/client'
import type { Irrigation } from '../api/types'
import LanguagePicker from '../farmer/components/LanguagePicker'
import { useFarmer } from '../farmer/FarmerContext'
import { useAsync } from '../lib/hooks'
import { Bone, Card, Loading } from '../ui/kit'
import { useAuth } from './AuthContext'
import { emailOk, nameOk, phoneOk, placeOk, showPhone, smsCodes } from './helpers'
import { Actions, Chips, CodePanel, Field, FormCard, Input, Primary, Secondary, Steps } from './parts'
import { usePublishDraft } from './progress'
import { useHumanCheck } from './humanCheck'
import WherePicker, { type Where } from './WherePicker'
import { isoDay } from '../lib/dates'

const IRRIGATION: Irrigation[] = ['rainfed', 'canal', 'borewell', 'open_well', 'farm_pond', 'drip', 'sprinkler']

interface FirstField {
  crop: string
  variety: string | null
  sowing_date: string
  /** What sowing_date is. Rice can be either, and they are three weeks apart. */
  date_basis: 'sown' | 'transplanted'
  area_acres: number
  irrigation: Irrigation
  soil_ph: number | null
}
const today = () => isoDay()

/** After a refused Next: put the farmer on the first field that is wrong, so
 *  the keyboard and a screen reader start where the fix is. Run after the
 *  render that shows the errors (Field marks itself data-invalid). */
function focusFirstInvalid(root: HTMLElement | null) {
  requestAnimationFrame(() => {
    const box = root?.querySelector<HTMLElement>('[data-invalid]')
    // A chip group's first button is its "Listen" one: take a chip instead.
    const target = box?.matches('input, select, textarea') ? box
      : box?.querySelector<HTMLElement>('input, select, textarea')
        ?? box?.querySelector<HTMLElement>('[aria-pressed]') ?? box?.querySelector<HTMLElement>('button')
    target?.focus()
    target?.scrollIntoView({ block: 'center' })
  })
}

/** The plots added so far, so a farmer can see what they have entered. */
function FieldList({ fields, crops, onRemove }: {
  fields: FirstField[]; crops?: { id: string; name: string }[] | null; onRemove: (i: number) => void
}) {
  const { t } = useFarmer()
  return (
    <ul className="space-y-2">
      {fields.map((x, i) => (
        <li key={i} className="flex items-center gap-2 rounded-xl bg-leaf/10 border border-leaf/30 px-3 py-2 text-[13px]">
          <span className="flex-1 min-w-0">
            <span className="font-medium">{crops?.find((c) => c.id === x.crop)?.name ?? x.crop}</span>
            <span className="text-soil-dark/75"> · {x.area_acres} {t('acres')} · {x.sowing_date}
              {x.date_basis === 'transplanted' ? ` (${t('dateBasisTransplanted')})` : ''}</span>
          </span>
          {/* -m keeps the row its height while the target is a full 44px. */}
          <button type="button" onClick={() => onRemove(i)} aria-label={t('authRemoveField')}
            className="-my-2 -mr-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-soil-dark/70 active:bg-soil-dark/5">
            <X className="w-5 h-5" aria-hidden />
          </button>
        </li>
      ))}
    </ul>
  )
}

/** Optional questions, folded away: a farmer should see a short form, and open
 *  this only if they have the details at hand. */
function MoreDetails({ open, onToggle, children }: { open: boolean; onToggle: () => void; children: ReactNode }) {
  const { t } = useFarmer()
  return (
    <div className="rounded-2xl border border-soil-dark/10 bg-white/60 lg:bg-cream/40">
      <button type="button" onClick={onToggle}
        aria-expanded={open}
        className="w-full flex items-center justify-between px-3 min-h-[48px] text-[14px] font-medium text-soil-dark/75">
        {open ? t('authMoreHide') : t('authMore')}
        <ChevronDown aria-hidden className={`w-4 h-4 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && <div className="px-3 pb-3 space-y-3">{children}</div>}
    </div>
  )
}

/** What a farmer is asked, and why: everything here drives their advice.
 *  Who they are and how to reach them; where the field is (weather, the
 *  district's disease history, the 5 km outbreak radius); the crop and sowing
 *  date (crop stage, which pests to watch for); area and water source (dose
 *  and irrigation advice); Soil Health Card pH when they have one. */
export default function SignupFarmer() {
  const { lang, setLang, t } = useFarmer()
  const { signIn } = useAuth()
  const crops = useAsync(() => api.crops(lang), [lang])
  // Whether the code can go by SMS. When it can, the mobile number is all a
  // farmer needs: most smallholders have no email, and a form that demanded
  // one turned them away at the first step.
  const options = useAsync(() => api.authOptions(lang), [lang])
  const smsOn = smsCodes(options.data)
  const [step, setStep] = useState(0)
  const [f, setF] = useState(() => ({
    name: '', phone: '', email: '', totalLand: '',
    crop: 'rice', variety: '', sowing: '',
    basis: '' as '' | 'sown' | 'transplanted',
    area: '', irrigation: 'rainfed' as Irrigation, ph: '',
    consent: false,
  }))
  // Every plot the farmer has sown. The one being filled in lives in `f`;
  // "I grow another crop too" pushes it here and clears the form for the next.
  const [fields, setFields] = useState<FirstField[]>([])
  const [where, setWhere] = useState<Where>({ state: '', district: '', village: '', taluka: '',
                                              lat: null, lon: null, fromGps: false })
  const [more, setMore] = useState(false)
  const [touched, setTouched] = useState(false)
  const human = useHumanCheck(lang)   // one token per code asked for, Resend included
  const form = useRef<HTMLDivElement>(null)
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }))

  const bad = {
    name: f.name.trim().length < 2 || !nameOk(f.name),
    phone: !phoneOk(f.phone),
    email: smsOn ? f.email.trim() !== '' && !emailOk(f.email) : !emailOk(f.email),
    where: !where.state || !where.district || where.village.trim().length < 2 || !placeOk(where.village)
      || (where.taluka.trim() !== '' && !placeOk(where.taluka)),
    totalLand: f.totalLand !== '' && !(parseFloat(f.totalLand) > 0),
    area: !(parseFloat(f.area) > 0 && parseFloat(f.area) <= 1000),
    sowing: !f.sowing || f.sowing > today(),
    basis: !!crops.data?.find((c) => c.id === f.crop)?.nursery_days && !f.basis,
    ph: f.ph !== '' && !(parseFloat(f.ph) >= 3 && parseFloat(f.ph) <= 11),
  }
  const stepOk = [
    !bad.name && !bad.phone && !bad.email,
    !bad.where && !bad.totalLand,
    !bad.area && !bad.sowing && !bad.ph && !bad.basis,
    f.consent,
  ]
  const next = () => {
    setTouched(true)
    if (stepOk[step]) {
      setTouched(false)
      setStep((s) => s + 1)
      window.scrollTo(0, 0)
    } else focusFirstInvalid(form.current)
  }
  const show = (k: keyof typeof bad) => touched && bad[k]

  const payload = () => ({
    name: f.name.trim(), phone: f.phone, email: f.email.trim() || null, lang,
    state: where.state, district: where.district.trim(), taluka: where.taluka.trim() || null,
    village: where.village.trim(),
    // No coordinates when the farmer refused location: the server looks the
    // place up, because everything the app says is read at a point.
    lat: where.lat, lon: where.lon, location_from_gps: where.fromGps && where.inField === true,
    total_land_acres: f.totalLand ? parseFloat(f.totalLand) : null, consent: f.consent,
    farms: [...fields, current()],
  })

  /** The field on screen right now. */
  const current = (): FirstField => ({
    crop: f.crop, variety: f.variety.trim() || null, sowing_date: f.sowing, area_acres: parseFloat(f.area),
    date_basis: f.basis || 'sown',
    irrigation: f.irrigation, soil_ph: f.ph ? parseFloat(f.ph) : null,
  })

  const addAnother = () => {
    setTouched(true)
    if (!stepOk[2]) return focusFirstInvalid(form.current)
    setFields((list) => [...list, current()])
    setF((x) => ({ ...x, crop: crops.data?.find((c) => c.id !== x.crop)?.id ?? x.crop, variety: '', area: '', ph: '', basis: '' }))
    setTouched(false)
    window.scrollTo(0, 0)
  }

  const titles = [t('authFarmerStep1'), t('authFarmerStep2'), t('authFarmerStep3'), t('authFarmerStep4')]
  const selectedCrop = crops.data?.find((c) => c.id === f.crop)

  // The profile the phone beside the form shows, as it stands. The field
  // being filled in joins the list once the farmer reaches it.
  usePublishDraft({
    role: 'farmer', name: f.name.trim(), phone: f.phone,
    place: [where.village, where.district, where.state].filter(Boolean).join(' · '),
    fields: [...fields, ...(step >= 2 ? [current()] : [])].map((x) => ({
      crop: x.crop,
      cropName: crops.data?.find((c) => c.id === x.crop)?.name ?? x.crop,
      area: Number.isFinite(x.area_acres) ? String(x.area_acres) : '',
      sowing: x.sowing_date,
      irrigation: t(`irr_${x.irrigation}`),
    })),
  })

  return (
    <div ref={form}>
      <FormCard>
      <Steps step={step} titles={titles} />

      {step === 0 && (
        <div className="space-y-4">
          {/* Two short boxes sit side by side once there is room for them. */}
          <div className="space-y-4 lg:space-y-0 lg:grid lg:grid-cols-2 lg:gap-4 lg:items-start">
            <Field label={t('authName')} error={show('name') && t(f.name.trim().length < 2 ? 'authFixField' : 'authLettersOnly')}>
              <Input value={f.name} onChange={(e) => set('name', e.target.value)} autoComplete="name" invalid={show('name')} />
            </Field>
            <Field label={t('authMobile')} hint={smsOn ? t('authMobileHintSms') : t('authMobileHint')}
              error={show('phone') && t('authBadPhone')}>
              {/* Not a lone Input, so Field cannot reach it: it hands the props over. */}
              {(aria) => (
                <div className="flex gap-2">
                  <span className="min-h-[48px] px-3 rounded-xl border border-soil-dark/20 bg-cream flex items-center text-[15px] text-soil-dark/75">+91</span>
                  <Input {...aria} value={f.phone} onChange={(e) => set('phone', e.target.value)} type="tel" inputMode="numeric"
                    autoComplete="tel-national" maxLength={14} placeholder="98XXXXXXXX" invalid={show('phone')} />
                </div>
              )}
            </Field>
          </div>
          <Field label={t('authEmail')} optional={smsOn} hint={smsOn ? t('authEmailHintOptional') : t('authEmailHint')}
            error={show('email') && t('authBadEmail')}>
            <Input value={f.email} onChange={(e) => set('email', e.target.value)} type="email" autoComplete="email"
              inputMode="email" placeholder="name@gmail.com" invalid={show('email')} />
          </Field>
          <div>
            <p className="text-[13px] font-medium text-soil-dark/80 mb-2">{t('authLanguage')}</p>
            <LanguagePicker variant="grid" onPick={setLang} />
          </div>
        </div>
      )}

      {step === 1 && (
        <div className="space-y-4">
          <WherePicker value={where} onChange={setWhere} showErrors={touched} askInField />
          <MoreDetails open={more} onToggle={() => setMore((m) => !m)}>
            <Field label={t('authTotalLand')} optional error={show('totalLand') && t('authFixField')}>
              <Input value={f.totalLand} onChange={(e) => set('totalLand', e.target.value)} type="number"
                inputMode="decimal" min="0.1" step="0.1" invalid={show('totalLand')} />
            </Field>
          </MoreDetails>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-4">
          <p className="text-sm text-soil-dark/75 -mt-2">{fields.length ? t('authFieldsHint') : t('authFirstField')}</p>
          {fields.length > 0 && <FieldList fields={fields} crops={crops.data} onRemove={(i) =>
            setFields((list) => list.filter((_, j) => j !== i))} />}
          {!crops.data ? (
            <Loading label={t('loading')}>
              <Bone className="h-3 w-16 rounded-full mb-2" />
              <div className="grid grid-cols-2 gap-2">
                {Array.from({ length: 4 }, (_, i) => <Bone key={i} className="h-12 rounded-xl" />)}
              </div>
            </Loading>
          ) : (
            <Field group label={t('crop')} say="helpCrop">
              <Chips columns={2} wide={4} value={[f.crop]} onChange={([c]) => set('crop', c)}
                options={crops.data.map((c) => ({ id: c.id, label: c.name }))} />
            </Field>
          )}
          {selectedCrop && !selectedCrop.photo_diagnosis && (
            <p className="text-[13px] rounded-xl bg-sky-50 text-sky-800 p-2.5">{t('photoLater')}</p>
          )}
          {!!selectedCrop?.nursery_days && (
            <Field group label={t('dateBasisAsk')} say="dateBasisWhy" error={show('basis') && t('dateBasisWhy')}>
              <Chips columns={2} value={f.basis ? [f.basis] : []} onChange={([v]) => set('basis', v)}
                options={[{ id: 'sown', label: t('dateBasisSown') }, { id: 'transplanted', label: t('dateBasisTransplanted') }]} />
              {/* Said once: when the farmer skipped it, the error above is this same sentence. */}
              {!show('basis') && <p className="mt-1 text-[13px] text-soil-dark/70">{t('dateBasisWhy')}</p>}
            </Field>
          )}
          <div className="space-y-4 lg:space-y-0 lg:grid lg:grid-cols-2 lg:gap-6 lg:items-start">
            <Field label={t('area')} say="helpArea" error={show('area') && t('authFixField')}>
              <Input value={f.area} onChange={(e) => set('area', e.target.value)} type="number" inputMode="decimal"
                min="0.1" step="0.1" invalid={show('area')} />
            </Field>
            <Field label={f.basis === 'transplanted' ? t('transplantDate') : t('sowingDateOnly')}
              say={selectedCrop?.nursery_days ? undefined : 'helpSowing'}
              error={show('sowing') && t('authFixField')}>
              <Input value={f.sowing} onChange={(e) => set('sowing', e.target.value)} type="date" max={today()}
                invalid={show('sowing')} />
            </Field>
          </div>
          <Field group label={t('authIrrigation')} say="helpIrrigation">
            <Chips columns={2} wide={4} value={[f.irrigation]} onChange={([v]) => set('irrigation', v)}
              options={IRRIGATION.map((id) => ({ id, label: t(`irr_${id}`) }))} />
          </Field>
          <MoreDetails open={more} onToggle={() => setMore((m) => !m)}>
            <Field label={t('authVariety')} optional>
              <Input value={f.variety} maxLength={80} onChange={(e) => set('variety', e.target.value)} placeholder="Jaya, MTU 1010…" />
            </Field>
            <Field label={t('soilPhCard')} hint={t('soilPhCardHint')} say="helpSoilPh"
              error={show('ph') && t('authFixField')}>
              <Input value={f.ph} onChange={(e) => set('ph', e.target.value)} type="number" inputMode="decimal"
                min="3" max="11" step="0.1" placeholder="6.8" invalid={show('ph')} />
            </Field>
          </MoreDetails>
          {fields.length < 5 && (
            <button type="button" onClick={addAnother}
              className="w-full min-h-[48px] rounded-2xl border-2 border-dashed border-leaf/40 text-leaf-deep text-sm font-semibold flex items-center justify-center gap-2 hover:bg-leaf/5 active:bg-leaf/10">
              <Plus className="w-4 h-4" aria-hidden />
              {t('authAddAnother')}
            </button>
          )}
        </div>
      )}

      {step === 3 && (
        <div className="space-y-4">
          <Card className="p-4">
            <p className="text-[13px] uppercase tracking-wider text-soil-dark/70 font-semibold mb-2">{t('authReview')}</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13px]">
              <dt className="text-soil-dark/70">{t('authName')}</dt><dd className="font-medium">{f.name}</dd>
              <dt className="text-soil-dark/70">{t('authMobile')}</dt><dd>{showPhone(f.phone)}</dd>
              {f.email.trim() && (
                <><dt className="text-soil-dark/70">{t('authEmail')}</dt><dd className="break-all">{f.email.trim()}</dd></>
              )}
              <dt className="text-soil-dark/70">{t('authVillage')}</dt>
              <dd>{[where.village, where.taluka, where.district, where.state].filter(Boolean).join(', ')}</dd>
              <dt className="text-soil-dark/70">{t('authFieldsTitle')}</dt>
              <dd>
                {[...fields, current()].map((x, i) => (
                  <span key={i} className="block">
                    {crops.data?.find((c) => c.id === x.crop)?.name ?? x.crop} · {x.area_acres} {t('acres')} ·{' '}
                    {t(`irr_${x.irrigation}`)} · {x.sowing_date}
                  </span>
                ))}
              </dd>
            </dl>
            <button type="button" onClick={() => setStep(0)} className="mt-1 inline-flex min-h-[44px] items-center text-[14px] text-leaf-deep font-medium">
              {t('authChange')}
            </button>
          </Card>
          {/* What is agreed to includes who else is involved, read before the tick. */}
          <p className="px-1 text-[13px] leading-snug text-soil-dark/65">{t('privacyOthers')}</p>
          <label className="flex gap-3 items-start rounded-2xl bg-white border border-soil-dark/10 p-3 cursor-pointer">
            <input type="checkbox" checked={f.consent} onChange={(e) => set('consent', e.target.checked)}
              className="mt-1 w-5 h-5 accent-leaf-deep shrink-0" />
            <span className="text-[13px] leading-snug text-soil-dark/80">{t('authConsent')}</span>
          </label>
          {f.consent && (
            <>
              {human.box}
              <CodePanel
                sendLabel={t('authSendCodeTo').replace('{to}', smsOn ? showPhone(f.phone) : f.email.trim())}
                note={smsOn ? t('authSmsNote') : undefined}
                request={() => api.requestOtp({ role: 'farmer', purpose: 'signup', email: f.email.trim() || undefined,
                                                phone: f.phone, lang, turnstile_token: human.spend() })}
                blocked={human.waiting}
                verify={async (challenge_id, code) => signIn(await api.signupFarmer({ ...payload(), challenge_id, code }))}
                submitLabel={t('authCreate')}
              />
            </>
          )}
        </div>
      )}

      {step < 3 && (
        <Actions>
          {step > 0 && <Secondary onClick={() => setStep((s) => s - 1)}>{t('back')}</Secondary>}
          <Primary onClick={next}>{t('authNext')}</Primary>
        </Actions>
      )}
      {step === 3 && (
        <Actions>
          <Secondary onClick={() => setStep(2)}>{t('back')}</Secondary>
        </Actions>
      )}
      </FormCard>

      <p className="mt-6 lg:mt-7 text-center text-sm text-soil-dark/70">
        {t('authHaveAccount')}{' '}
        <Link to="/login?role=farmer" className="text-leaf-deep font-semibold underline underline-offset-2">{t('authLogin')}</Link>
      </p>
    </div>
  )
}
