// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useState } from 'react'
import { BellRing, CloudSun, Loader2, Mail, Smartphone } from 'lucide-react'
import { api } from '../../api/client'
import type { Contact, EmailPref } from '../../api/types'
import { useAuth } from '../../auth/AuthContext'
import { useAsync } from '../../lib/hooks'
import { disablePush, enablePush, pushState, type PushState } from '../../lib/push'
import { farmerMessage } from '../errors'
import { useFarmer } from '../FarmerContext'
import { PANEL, PRIMARY, SECONDARY } from '../tokens'
import { FarmerError, PanelHead } from '../ui'
import { EmailConfirm } from './ContactConfirm'
import DemoNotice, { useReadOnlyFarm } from './DemoNotice'
import LastKnown from './LastKnown'
import { Advisories } from '../screens/Weather'

/** The weather notices issued to this farm, newest first; opening marks them read. */
export function NoticeInbox() {
  const { farmId, lang, t, setUnread } = useFarmer()
  const n = useAsync(() => api.notices(farmId!, lang), [farmId, lang], ['notices', farmId!, lang].join(':'))
  const readOnly = useReadOnlyFarm() !== null
  useEffect(() => {
    if (!n.data || n.data.unread === 0) return
    // A shared demo field is everybody's: seeing its warnings clears the badge
    // on this screen only, and leaves them unread for the next visitor.
    if (readOnly) { setUnread(0); return }
    api.markRead(farmId!).then(() => setUnread(0)).catch(() => undefined)
  }, [n.data, farmId, setUnread, readOnly])
  const items = n.data?.items ?? []
  const active = items.filter((x) => x.active)
  const past = items.filter((x) => !x.active).slice(0, 5)
  return (
    <section className={`${PANEL} p-5 lg:p-6`}>
      <PanelHead icon={CloudSun} title={t('noticesTitle')} />
      {/* A failed request is not an empty inbox: "no warnings" said to a
          farmer out of signal is reassurance the app has no grounds for. */}
      {n.error && n.data && <div className="mt-3"><LastKnown at={n.savedAt} onRetry={n.reload} /></div>}
      <div className="mt-4">
        {n.error && !n.data ? (
          <FarmerError error={n.error} onRetry={n.reload} />
        ) : n.loading && !n.data ? null : active.length === 0 ? (
          <p className="rounded-[20px] bg-[#f5f7f1] p-4 text-[15px] text-soil-dark/80">{t('noNotices')}</p>
        ) : (
          <Advisories items={active} />
        )}
      </div>
      {past.length > 0 && (
        <ul className="mt-4 divide-y divide-soil-dark/[0.07]">
          {past.map((x) => (
            <li key={x.notice_id} className="flex items-center gap-3 py-2.5 text-[14px] text-soil-dark/75">
              <span className="min-w-0 flex-1 truncate">{x.title}</span>
              <span className="shrink-0 rounded-full bg-soil-dark/5 px-2.5 py-0.5 text-[13px]">{t('expired')}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

const PREFS: EmailPref[] = ['warnings', 'all', 'digest', 'off']

/** Phone notifications (Web Push) and email, per farm. */
export function NotifySettings() {
  const { farmId, lang, t } = useFarmer()
  const { me, update } = useAuth()
  // A shared demonstration field is everybody's, so nobody puts their address
  // on its warnings — the next visitor would inherit it, and the mail would
  // be about somebody else's crop.
  const readOnly = useReadOnlyFarm() !== null
  const [push, setPush] = useState<PushState | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  // What the last press came to: good news in green, a failure in ember.
  // A failure printed in green as a status read as though the email went.
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null)
  const [contact, setContact] = useState<Contact | null>(null)
  const [contactError, setContactError] = useState<Error | null>(null)
  const [pref, setPref] = useState<EmailPref>('warnings')
  // A field's mail goes to the address the account proved and nowhere else:
  // typed here it was the one address nobody had to prove, and a typo had the
  // farmer's crop and village mailed to a stranger.
  const proved = me?.email ?? null
  // The field carries no address (or an older one): nothing is mailed for it,
  // whatever the choices below would say, so it reads as off until turned on.
  const mailOn = contact !== null && contact.email !== null && contact.email === proved

  const loadContact = () => {
    setContactError(null)
    api.contact(farmId!).then((c) => {
      setContact(c)
      setPref(c.email_pref)
    }).catch((e: Error) => setContactError(e))
  }
  useEffect(() => {
    pushState(farmId!).then(setPush).catch(() => setPush('unsupported'))
    loadContact()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [farmId])

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      setMsg({ text: farmerMessage(e, t, lang), ok: false })
    } finally {
      setBusy(null)
    }
  }

  const togglePush = () => run('push', async () => {
    setPush(push === 'on' ? await disablePush() : await enablePush(farmId!))
  })
  // The choice belongs to the account, so Profile, which reads it from there,
  // must hear of it too.
  const chosen = (c: Contact) => {
    setPref(c.email_pref)
    if (me) update({ ...me, email_pref: c.email_pref })
  }
  const save = () => run('save', async () => {
    const c = await api.saveContact(farmId!, proved, pref)
    setContact(c)
    // What the server will actually do, not what was picked: the two once
    // differed, and the screen said "Saved" over a choice that did nothing.
    chosen(c)
    setMsg({ text: t('saved'), ok: true })
  })
  // One press puts the field back on the account's address. A field whose
  // choice was "no emails" is turned on to the default, or the press would do
  // nothing the farmer could see.
  const turnOn = () => run('save', async () => {
    const c = await api.saveContact(farmId!, proved, pref === 'off' ? 'warnings' : pref)
    setContact(c)
    chosen(c)
  })
  const sent = (status: string) => setMsg({ text: status === 'sent' ? t('emailSentLive') : t('emailSentOutbox'), ok: true })

  if (readOnly) return <DemoNotice />

  return (
    <section className={`${PANEL} space-y-4 p-5`}>
      <PanelHead icon={BellRing} title={t('notifyTitle')} sub={t('notifySub')} />

      <div className="flex items-center gap-3 rounded-[20px] bg-[#f5f7f1] p-3.5">
        <Smartphone className="h-5 w-5 shrink-0 text-leaf-deep" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold">{t('phoneAlerts')}</p>
          <p className="text-[13px] text-soil-dark/75">
            {push === 'on' ? t('phoneOn') : push === 'blocked' ? t('phoneBlocked') : push === 'unsupported' ? t('phoneUnsupported') : ''}
          </p>
        </div>
        {push === 'on' || push === 'off' ? (
          <button onClick={togglePush} disabled={busy !== null}
            className={`min-h-[44px] shrink-0 rounded-full px-4 text-[14px] font-semibold ${push === 'on' ? 'bg-white ring-1 ring-soil-dark/15' : 'bg-[#2f6a39] text-white'}`}>
            {busy === 'push' ? <Loader2 className="h-4 w-4 animate-spin" /> : push === 'on' ? t('phoneTurnOff') : t('phoneTurnOn')}
          </button>
        ) : null}
      </div>
      {push === 'on' && (
        <button onClick={() => run('ptest', () => api.pushTest(farmId!, lang))} className="inline-flex min-h-[44px] items-center px-2 -mx-2 text-[14px] font-medium text-leaf-deep">
          {busy === 'ptest' ? '…' : t('sendTest')}
        </button>
      )}

      {/* Until the field's saved choice has arrived the buttons below are not
          the farmer's: saving over it would undo what they chose before. */}
      {proved && contactError && !contact ? (
        <FarmerError error={contactError} onRetry={loadContact} />
      ) : proved ? (
        <div className="space-y-3">
          <p className="flex min-w-0 items-center gap-2 rounded-[20px] bg-[#f5f7f1] p-3.5 text-[15px]">
            <Mail className="h-5 w-5 shrink-0 text-leaf-deep" aria-label={t('emailLabel')} />
            <span className="min-w-0 break-all font-semibold">{proved}</span>
          </p>
          {contact !== null && !mailOn ? (
            <div className="flex items-center gap-3 rounded-[20px] bg-[#fbf1e4] p-3.5">
              <p className="min-w-0 flex-1 text-[15px] font-semibold text-soil-dark">{t('emailFieldOff')}</p>
              <button onClick={turnOn} disabled={busy !== null}
                className="min-h-[44px] shrink-0 rounded-full bg-[#2f6a39] px-4 text-[14px] font-semibold text-white">
                {busy === 'save' ? <Loader2 className="h-4 w-4 animate-spin" /> : t('phoneTurnOn')}
              </button>
            </div>
          ) : mailOn && (
            <>
              <div className="grid gap-2">
                {PREFS.map((p) => (
                  <label key={p} className={`flex min-h-[48px] cursor-pointer items-center gap-3 rounded-2xl px-4 text-[15px] ring-1 transition-colors ${
                    pref === p ? 'bg-[#e3efd9] font-medium text-leaf-deep ring-[#4b8b3b]/40' : 'bg-white ring-soil-dark/10 hover:bg-[#f5f7f1]'}`}>
                    <input type="radio" name="email-pref" checked={pref === p} onChange={() => setPref(p)} className="h-4 w-4 accent-[#2f6a39]" />
                    {t(`emailPref_${p}`)}
                  </label>
                ))}
              </div>
              <button onClick={save} disabled={busy !== null} className={PRIMARY}>
                {busy === 'save' ? <Loader2 className="h-5 w-5 animate-spin" /> : t('saveBtn')}
              </button>
              <div className="grid grid-cols-2 gap-2">
                <button onClick={() => run('etest', async () => sent((await api.emailTest(farmId!)).status))} disabled={busy !== null}
                  className={`${SECONDARY} px-3 text-[14px]`}>
                  {busy === 'etest' ? '…' : t('emailTestBtn')}
                </button>
                <button onClick={() => run('esum', async () => sent((await api.emailSummary(farmId!)).status))} disabled={busy !== null}
                  className={`${SECONDARY} px-3 text-[14px]`}>
                  {busy === 'esum' ? '…' : t('emailSummaryBtn')}
                </button>
              </div>
            </>
          )}
        </div>
      ) : !me?.is_demo && (
        // No proved address yet: prove one here rather than send the farmer
        // looking for it on another screen.
        <EmailConfirm key={me?.pending_email ?? ''} pending={me?.pending_email ?? null} />
      )}
      {msg && (msg.ok
        ? <p role="status" className="text-center text-[14px] text-leaf-deep">{msg.text}</p>
        : <p role="alert" className="text-center text-[14px] font-medium text-ember">{msg.text}</p>)}
    </section>
  )
}
