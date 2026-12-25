// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState, type ReactNode } from 'react'
import { Loader2 } from 'lucide-react'
import { api } from '../../api/client'
import type { Me, OtpSent } from '../../api/types'
import { useAuth } from '../../auth/AuthContext'
import { useFarmer } from '../FarmerContext'
import { FIELD, PRIMARY, SECONDARY } from '../tokens'
import { FarmerError } from '../ui'

/** One way to prove an email or a mobile number: a code sent there, typed
 *  back. Nothing is sent to an address, and no field's alerts are tied to a
 *  number, until it has come back — otherwise anyone could put someone else's
 *  on their account and have the app write to a stranger. */
function CodeCard({ title, body, send, verify, sendLabel, confirmLabel, disabled, children }: {
  title: string
  body: string
  send: () => Promise<OtpSent>
  verify: (challenge: string, code: string) => Promise<Me>
  sendLabel: string
  confirmLabel: string
  disabled?: boolean
  /** What to show before the code is asked for: the address box, for an email. */
  children?: ReactNode
}) {
  const { t } = useFarmer()
  const { update } = useAuth()
  const [sent, setSent] = useState<{ id: string; to: string; digits: number } | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }
  const ask = () => run(async () => {
    const r = await send()
    setSent({ id: r.challenge_id, to: r.sent_to, digits: r.digits })
    setCode('')
  })
  const check = () => run(async () => {
    if (sent) update(await verify(sent.id, code.trim()))
  })

  return (
    <div className="mt-4 space-y-3 rounded-[20px] bg-[#fbf0dc] p-4">
      <p className="text-[16px] font-semibold text-[#7a4f12]">{title}</p>
      <p className="text-[14px] text-soil-dark/80">{body}</p>
      {!sent ? (
        <>
          {children}
          <button onClick={ask} disabled={busy || disabled} className={PRIMARY}>
            {busy && <Loader2 className="h-5 w-5 animate-spin" />}
            {sendLabel}
          </button>
        </>
      ) : (
        <>
          <p className="text-[14px] text-soil-dark/85">{t('authCodeSent').replace('{to}', sent.to)}</p>
          <input inputMode="numeric" autoComplete="one-time-code" maxLength={sent.digits} value={code}
            aria-label={t('authEnterCode')} placeholder={t('authEnterCode')}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
            className={`${FIELD} mt-0 bg-white text-center text-[22px] tracking-[0.4em] tabular-nums`} />
          <button onClick={check} disabled={busy || code.length < sent.digits} className={PRIMARY}>
            {busy && <Loader2 className="h-5 w-5 animate-spin" />}
            {confirmLabel}
          </button>
          <button onClick={ask} disabled={busy} className={`${SECONDARY} w-full`}>{t('authResend')}</button>
        </>
      )}
      {error && <FarmerError error={error} />}
    </div>
  )
}

/** An email the farmer gave at an SMS sign-up, or none: proved by a code sent
 *  to it before anything else is ever sent there. */
export function EmailConfirm({ pending }: { pending: string | null }) {
  const { t, lang } = useFarmer()
  const [email, setEmail] = useState(pending ?? '')
  return (
    <CodeCard
      title={pending ? t('emailConfirmTitle') : t('emailAddTitle')}
      body={pending ? t('emailConfirmBody').replace('{email}', pending) : t('emailAddBody')}
      // The address already waiting is sent as null: the server uses the one it holds.
      send={() => api.addEmail(pending && email.trim() === pending ? null : email.trim(), lang)}
      verify={(id, code) => api.verifyEmail(id, code, lang)}
      sendLabel={t('emailSendCode')} confirmLabel={t('emailConfirmBtn')} disabled={!email.trim()}>
      <input type="email" inputMode="email" autoComplete="email" value={email} aria-label={t('emailLabel')}
        placeholder={t('emailPlaceholder')} onChange={(e) => setEmail(e.target.value)} className={`${FIELD} mt-0 bg-white`} />
    </CodeCard>
  )
}

/** A mobile number typed at a sign-up whose code went by email. Nobody has
 *  shown they hold it, so no SMS warning goes to it and no texted reply is
 *  read from it until a code texted there comes back. Offered only where the
 *  server can send a text at all. */
export function PhoneConfirm({ pending }: { pending: string }) {
  const { t, lang } = useFarmer()
  return (
    <CodeCard
      title={t('phoneConfirmTitle')}
      body={t('phoneConfirmBody').replace('{phone}', pending)}
      send={() => api.addPhone(lang)}
      verify={(id, code) => api.verifyPhone(id, code, lang)}
      sendLabel={t('emailSendCode')} confirmLabel={t('phoneConfirmBtn')} />
  )
}
