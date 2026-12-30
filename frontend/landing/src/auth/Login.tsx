// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Loader2, MonitorSmartphone, Sprout, UserCheck } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { Role } from '../api/types'
import { useFarmer } from '../farmer/FarmerContext'
import { useAsync } from '../lib/hooks'
import { useAuth } from './AuthContext'
import { emailOk, phoneOk, smsCodes } from './helpers'
import { CodePanel, Field, FormCard, Input, Primary, TrustDevice } from './parts'
import { ErrorBox } from '../ui/kit'
import { useHumanCheck } from './humanCheck'
import { deviceId } from './device'
import { noteTrusted, wasTrusted } from './trusted'

export function RoleSwitch({ role, onChange }: { role: Role; onChange: (r: Role) => void }) {
  const { t } = useFarmer()
  return (
    <div role="tablist" className="grid grid-cols-2 rounded-full bg-[#f6f1e6] p-1">
      {(['farmer', 'expert'] as const).map((r) => {
        const Icon = r === 'farmer' ? Sprout : UserCheck
        return (
          <button key={r} role="tab" aria-selected={role === r} onClick={() => onChange(r)}
            className={`min-h-[44px] rounded-full text-[14px] font-semibold flex items-center justify-center gap-1.5 transition-colors ${
              role === r ? 'bg-[#1d4a2c] text-cream shadow-sm' : 'text-soil-dark/75 hover:text-soil-dark active:bg-soil-dark/5'}`}>
            <Icon className="w-4 h-4" aria-hidden />
            {t(r === 'farmer' ? 'authFarmer' : 'authExpert')}
          </button>
        )
      })}
    </div>
  )
}

/** One-tap sign-in, on a browser its owner chose to trust after a code.
 *
 *  An officer's browser is checked as the tab opens, so the button can say
 *  whose account it is, and so is a phone its farmer has already chosen to
 *  trust. Any other farmer's is not looked at until they press: opening the
 *  sign-in page is not a choice to have their phone recognised. */
function OneTap({ role }: { role: Role }) {
  const { lang, t } = useFarmer()
  const { signIn } = useAuth()
  const [known] = useState(() => role === 'expert' || wasTrusted(role))
  const [state, setState] = useState<'checking' | 'ask' | 'ready' | 'unset' | 'unreadable'>(
    known ? 'checking' : 'ask')
  const [who, setWho] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  /** Whether this browser may sign this role in, and whose account it is. */
  const check = useCallback(async () => {
    const id = await deviceId()
    if (!id) return { id, state: 'unreadable' as const, who: null }
    const r = await api.deviceCheck(id, role)
    if (r.available) noteTrusted(role)
    else if (wasTrusted(role)) noteTrusted(null)
    return { id, state: r.available ? 'ready' as const : 'unset' as const, who: r.who ?? r.email ?? null }
  }, [role])

  useEffect(() => {
    if (!known) return
    let live = true
    check()
      .then((r) => { if (live) { setState(r.state); setWho(r.who) } })
      // No signal says nothing about whether it is set up: let them try it.
      .catch(() => { if (live) setState('ask') })
    return () => { live = false }
  }, [known, check])

  const tap = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = state === 'ready' ? { id: await deviceId(), state } : await check()
      if (r.state === 'ready' && r.id) signIn(await api.deviceLogin(r.id, lang, role))
      else setState(r.id ? r.state : 'unreadable')
    } catch (e) {
      setError(e as Error)
      if ((e as ApiError).status === 401) setState('unset')   // no longer trusted; offline, the button stays
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-5 space-y-3">
      {state === 'ready' ? (
        <div className="rounded-2xl bg-[#eef5ec] p-4 ring-1 ring-leaf-deep/20">
          <Primary onClick={() => void tap()} busy={busy}>
            <MonitorSmartphone className="h-5 w-5" aria-hidden />
            {t('authDeviceSignIn')}
          </Primary>
          {who && <p className="mt-2 text-center text-[13px] text-soil-dark/75">{t('authDeviceAs').replace('{who}', who)}</p>}
        </div>
      ) : state === 'ask' ? (
        <button type="button" onClick={() => void tap()} disabled={busy}
          className="flex w-full items-start gap-3 rounded-2xl bg-[#eef5ec] p-4 text-left ring-1 ring-leaf-deep/20 hover:bg-[#e6f0e3] disabled:opacity-60">
          <DeviceLine busy={busy} title={t('authDeviceSignIn')} text={t('authDeviceTry')} />
        </button>
      ) : (
        <div className="flex items-start gap-3 rounded-2xl bg-[#f6f1e6] p-4 ring-1 ring-soil-dark/10" role="status">
          <DeviceLine busy={state === 'checking'} title={t('authDeviceSignIn')}
            text={t(state === 'checking' ? 'loading' : state === 'unreadable' ? 'authDeviceNone' : 'authDeviceHow')} />
        </div>
      )}
      {error && <ErrorBox offlineLabel={t('offline')} error={error} />}
      <div className="flex items-center gap-3 text-[13px] font-medium text-soil-dark/70">
        <span className="h-px flex-1 bg-soil-dark/10" />{t('authDeviceOr')}<span className="h-px flex-1 bg-soil-dark/10" />
      </div>
    </div>
  )
}

function DeviceLine({ busy, title, text }: { busy: boolean; title: string; text: string }) {
  const Icon = busy ? Loader2 : MonitorSmartphone
  return (
    <>
      <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-white text-leaf-deep ring-1 ring-soil-dark/10">
        <Icon className={`h-5 w-5 ${busy ? 'motion-safe:animate-spin' : ''}`} aria-hidden />
      </span>
      <span className="min-w-0">
        <span className="block text-[15px] font-semibold text-soil-dark">{title}</span>
        <span className="mt-0.5 block text-[13px] leading-snug text-soil-dark/75">{text}</span>
      </span>
    </>
  )
}

export default function Login() {
  const { lang, t } = useFarmer()
  const { signIn } = useAuth()
  const [params, setParams] = useSearchParams()
  const role: Role = params.get('role') === 'expert' ? 'expert' : 'farmer'
  const [identifier, setIdentifier] = useState('')
  const [ready, setReady] = useState(false)
  // One token per code asked for: "Resend" with the first one spent was refused.
  const human = useHumanCheck(lang)
  const [demoBusy, setDemoBusy] = useState<Role | null>(null)
  const [demoError, setDemoError] = useState<Error | null>(null)
  const options = useAsync(() => api.authOptions(lang), [lang])
  // An officer's browser goes with their code, so a sign-in from a new one is
  // reported to them. A farmer's is read and sent only if they choose one tap:
  // the button (OneTap) or the tick below (backend/app/browsers.py).
  const [device, setDevice] = useState<string | undefined>()
  const [trust, setTrust] = useState(false)
  useEffect(() => {
    if (role !== 'expert') return
    let live = true
    void deviceId().then((id) => { if (live) setDevice(id) })
    return () => { live = false }
  }, [role])

  const byEmail = identifier.includes('@')
  const valid = byEmail ? emailOk(identifier) : phoneOk(identifier)
  // Where the code is going, said before it is sent. A farmer's mobile number
  // gets it by SMS when the server can send one; an email address, an officer,
  // and everyone while SMS is off get it by email.
  const smsOn = smsCodes(options.data)
  const note = role === 'farmer' && !byEmail && smsOn ? t('authSmsNote')
    : smsOn ? t('authEmailCodeNote') : undefined
  const setRole = (r: Role) => {
    params.set('role', r)
    setParams(params, { replace: true })
    setReady(false)
    setTrust(false)   // a tick from the other tab does not carry
  }

  const demo = async (r: Role) => {
    setDemoBusy(r)
    setDemoError(null)
    try {
      signIn(await api.demoLogin(r))
    } catch (e) {
      setDemoError(e as Error)
    } finally {
      setDemoBusy(null)
    }
  }

  return (
    <div className="space-y-6">
      <FormCard>
        <RoleSwitch role={role} onChange={setRole} />

        {/* Both ways in, in sight from the first screen: this device (one
            tap, once trusted) and a one-time code below. The key starts each
            tab afresh: it offers only its own role's account. */}
        {!ready && <OneTap key={role} role={role} />}

        {!ready ? (
          <form className="mt-5 space-y-4" onSubmit={(e) => { e.preventDefault(); if (valid) setReady(true) }}>
            <Field label={t('authIdentifier')}>
              <Input value={identifier} onChange={(e) => setIdentifier(e.target.value)} autoComplete="username"
                inputMode={/^[\d\s+-]*$/.test(identifier) && identifier ? 'tel' : 'email'}
                placeholder={role === 'expert' ? 'name@kvk.org.in · 98XXXXXXXX' : '98XXXXXXXX'} />
            </Field>
            <Primary type="submit" disabled={!valid}>{t('authNext')}</Primary>
          </form>
        ) : (
          <div className="mt-5 space-y-3">
            <div className="flex items-center justify-between gap-2 rounded-xl bg-[#fbf8f1] border border-soil-dark/10 pl-3 pr-1 py-0.5 text-[15px]">
              <span className="min-w-0 truncate">{identifier}</span>
              {/* A thumb-sized target: a mistyped number is fixed here. */}
              <button type="button" className="inline-flex min-h-[44px] shrink-0 items-center px-3 text-leaf-deep font-medium" onClick={() => setReady(false)}>{t('authChange')}</button>
            </div>
            {human.box}
            <CodePanel
              sendLabel={t('authSendCode')}
              request={() => api.requestOtp({ role, purpose: 'login', identifier: identifier.trim(), lang,
                                              turnstile_token: human.spend(), device: role === 'expert' ? device : undefined })}
              blocked={human.waiting}
              verify={async (id, code) => {
                const me = await api.login(id, code, role, lang, role === 'expert' ? device : undefined)
                // Trusting is a nicety on top of a sign-in that has already
                // happened: if it fails, they are still in.
                if (trust) {
                  const browser = await deviceId()
                  if (browser) await api.deviceTrust(browser, lang).then(() => noteTrusted(role), () => undefined)
                }
                signIn(me)
              }}
              submitLabel={t('authVerify')}
              note={note}
            />
            <TrustDevice checked={trust} onChange={setTrust} />
          </div>
        )}

        <p className="mt-6 border-t border-soil-dark/10 pt-5 text-center text-sm text-soil-dark/75">
          {t('authNoAccount')}{' '}
          <Link to={`/signup/${role}`} className="inline-flex min-h-[44px] items-center text-leaf-deep font-semibold underline underline-offset-2">
            {t('authCreateAccount')}
          </Link>
        </p>
      </FormCard>

      {options.data?.demo_login && (
        <div className="rounded-[22px] bg-[#fbf3df] p-4 ring-1 ring-[#e8b450]/40 space-y-3 lg:p-5">
          <p className="text-[13px] font-semibold text-[#8a5a17]">{t('authTryDemo')}</p>
          <div className="grid grid-cols-2 gap-2">
            {(['farmer', 'expert'] as const).map((r) => (
              <button key={r} onClick={() => void demo(r)} disabled={demoBusy !== null}
                className="min-h-[44px] rounded-[22px] bg-white px-3 py-1 text-[13px] font-semibold leading-tight text-[#1f3a26] ring-1 ring-[#e8b450]/50 transition hover:bg-[#fff8e8] disabled:opacity-60">
                {demoBusy === r ? '…' : t(r === 'farmer' ? 'authDemoFarmer' : 'authDemoExpert')}
              </button>
            ))}
          </div>
          {demoError && <p role="alert" className="text-[13px] text-ember">{(demoError as ApiError).message}</p>}
        </div>
      )}
    </div>
  )
}
