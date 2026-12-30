// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useMemo, useState, type ReactNode } from 'react'
import {
  Camera, Check, CheckCircle2, Eye, EyeOff, Hourglass, Loader2, MessageCircleQuestion, MessageSquareText, Minus,
  PhoneCall, PhoneMissed, Send, Sprout, TrendingDown,
} from 'lucide-react'
import { api } from '../api/client'
import type { CaseBundle, CaseMessage, ContactRow, FollowUpSaid, Treated } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { useAsync } from '../lib/hooks'
import { dateLocale } from '../lib/i18n'
import { Card } from '../ui/kit'
import { useToast } from '../ui/Toast'
import { useOT } from '../officer/lang'
import { DAREA, DFIELD, DGO, noteLang } from './labels'

/** Questions a farmer may have waiting at once (talk.MAX_WAITING). */
const MAX_WAITING = 3

/** A day and a time, as this language writes them. */
function useWhen() {
  const { lang } = useOT()
  return (iso: string) => new Date(iso).toLocaleString(dateLocale(lang), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

const NEWS = {
  got_worse: { icon: TrendingDown, cls: 'bg-[#fdf0ed] text-[#9a2f17]' },
  improved: { icon: CheckCircle2, cls: 'bg-[#eef6ea] text-[#24502d]' },
  no_change: { icon: Minus, cls: 'bg-[#fdf5e6] text-[#7a4f12]' },
  replied: { icon: MessageSquareText, cls: 'bg-[#e8f1fa] text-[#1d4e78]' },
} as const

/** The farmer's last word, at the top of the case. "Better" may close it: the
 *  farmer's own answer, and no diagnosis put in anybody's mouth. */
export function NewsBanner({ b, onClosed }: { b: CaseBundle; onClosed: () => void }) {
  const { t } = useOT()
  const when = useWhen()
  const { say, complain } = useToast()
  const demo = useAuth().me?.is_demo === true
  const [busy, setBusy] = useState(false)
  const n = b.news
  if (b.case.status !== 'open' || !n?.news) return null
  const { icon: Icon, cls } = NEWS[n.news]
  const close = async () => {
    setBusy(true)
    try {
      await api.closeBetter(b.case.id)
      say(t('offClosedToast'))
      onClosed()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div role="status" className={`flex flex-wrap items-center gap-x-4 gap-y-3 rounded-[22px] px-5 py-4 ${cls}`}>
      <Icon className="h-6 w-6 shrink-0" aria-hidden />
      <p className="min-w-[12rem] flex-1 text-[16px] font-semibold leading-snug">
        {t(`offNews_${n.news}`)}
        {n.news_at && <span className="block text-[13px] font-normal opacity-80">{when(n.news_at)}</span>}
      </p>
      {b.says_better && !b.advising && !demo && (
        <span className="flex flex-wrap items-center gap-3">
          <span className="max-w-[15rem] text-[13px] leading-snug opacity-85">{t('offCloseBetterNote')}</span>
          <button onClick={() => void close()} disabled={busy} className={DGO}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" aria-hidden />} {t('offCloseBetter')}
          </button>
        </span>
      )}
    </div>
  )
}

const contactKey = (c: Pick<ContactRow, 'kind' | 'outcome'>) => `offContact_${c.kind}_${c.outcome}`

/** Everything the farmer has told the office about this case, in one place and
 *  in order: what they wrote, their field checks, each question with its
 *  answer, and what was said on the telephone. */
export function FarmerSaid({ b, onChanged }: { b: CaseBundle; onChanged: () => void }) {
  const { t } = useOT()
  const talk = useMemo(() => {
    const rows: { at: string; key: string; node: ReactNode }[] = [
      ...(b.conversation ?? []).map((m) => ({ at: m.asked_at, key: `m${m.id}`, node: <Exchange m={m} b={b} onChanged={onChanged} /> })),
      ...(b.contacts ?? []).map((c) => ({ at: c.at, key: `c${c.id}`, node: <ContactLine c={c} /> })),
    ]
    return rows.sort((x, y) => x.at.localeCompare(y.at))
  }, [b, onChanged])
  // A field check asked from this page is in the exchange already.
  const asked = new Set((b.conversation ?? []).map((m) => m.key))
  const checks = b.doubt_doctor.filter((d) => !asked.has(`cue:${d.cue_id}`))
  const empty = talk.length === 0 && checks.length === 0 && b.farmer_report.length === 0
  return (
    <Card className="p-5">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold">
        <Sprout className="h-5 w-5 text-[#2f6a39]" aria-hidden /> {t('offSaid')}
      </h2>
      {empty && <p className="mt-3 text-[14px] text-soil-dark/70">{t('offSaidNone')}</p>}
      <div className="mt-3 space-y-3">
        {b.farmer_report.map((r, i) => (
          <p key={`r${i}`} className="rounded-2xl bg-[#fdf0ed] p-3.5 text-[15px] leading-relaxed">“{r.answer}”</p>
        ))}
        {checks.map((d, i) => (
          <div key={`d${i}`} className="rounded-2xl bg-[#f8f6f0] p-3.5 text-[14px]">
            <p className="leading-snug text-soil-dark/75">{d.question}</p>
            <p className="mt-1 text-[15px] font-semibold">
              {d.answer === 'unknown' ? t('offCantTell') : d.answer === 'yes' ? t('offYes') : d.answer === 'no' ? t('offNo') : d.answer}
            </p>
          </div>
        ))}
        {talk.map((r) => <div key={r.key}>{r.node}</div>)}
      </div>
    </Card>
  )
}

/** One question, whether it has been opened, and the answer. */
function Exchange({ m, b, onChanged }: { m: CaseMessage; b: CaseBundle; onChanged: () => void }) {
  const { t, lang } = useOT()
  const when = useWhen()
  const { complain } = useToast()
  const demo = useAuth().me?.is_demo === true
  const [busy, setBusy] = useState(false)
  const back = async () => {
    setBusy(true)
    try {
      await api.withdrawQuestion(b.case.id, m.id, lang)
      onChanged()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const seen = m.reading?.name && m.reading.confidence != null
    ? t('offAnswerReading', { name: m.reading.name, pct: Math.round(m.reading.confidence * 100) }) : null
  return (
    <div className={`rounded-2xl p-3.5 ${m.answered_at ? 'bg-[#e8f1fa]/70' : 'bg-[#f8f6f0]'} ${m.withdrawn ? 'opacity-60' : ''}`}>
      <p className="text-[14px] leading-snug text-soil-dark/80">{m.question}</p>
      {m.answered_at ? (
        <div className="mt-2 flex items-start gap-3">
          {m.photo && (
            <a href={m.photo} target="_blank" rel="noreferrer" className="h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-[#eef3e6]">
              <img src={m.photo} alt={t('offAnswerPhoto')} className="h-full w-full object-cover" />
            </a>
          )}
          <div className="min-w-0">
            {(m.answer_name || m.answer_text) && (
              <p className="text-[16px] font-semibold leading-snug">
                {m.answer_name}{m.answer_name && m.answer_text ? ' · ' : ''}{m.answer_text && `“${m.answer_text}”`}
              </p>
            )}
            {seen && <p className="mt-0.5 text-[13px] text-soil-dark/75">{seen}</p>}
            <p className="mt-0.5 text-[12px] text-soil-dark/65">{when(m.answered_at)}</p>
          </div>
        </div>
      ) : (
        <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-soil-dark/75">
          <span>{t('offAskedBy', { name: m.asked_by, when: when(m.asked_at) })}</span>
          {m.withdrawn ? <span className="font-medium">{t('offTakenBack')}</span> : (
            <>
              <span className={`flex items-center gap-1 font-medium ${m.seen_at ? 'text-[#2f6a39]' : 'text-[#9a6210]'}`}>
                {m.seen_at ? <Eye className="h-3.5 w-3.5" aria-hidden /> : <EyeOff className="h-3.5 w-3.5" aria-hidden />}
                {m.seen_at ? t('offOpenedOn', { when: when(m.seen_at) }) : t('offNotOpened')}
              </span>
              {m.waiting && !b.advising && !demo && (
                <button onClick={() => void back()} disabled={busy}
                  className="-my-2 min-h-[40px] font-medium underline underline-offset-2 hover:text-soil-dark disabled:opacity-50">
                  {t('offTakeBack')}
                </button>
              )}
            </>
          )}
        </p>
      )}
    </div>
  )
}

export function ContactLine({ c }: { c: ContactRow }) {
  const { t } = useOT()
  const when = useWhen()
  const Icon = c.kind === 'visit' ? Sprout : c.outcome === 'reached' ? PhoneCall : PhoneMissed
  return (
    <div className="flex gap-2.5 rounded-2xl bg-[#f8f6f0] p-3.5 text-[14px]">
      <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${c.outcome === 'reached' ? 'text-[#2f6a39]' : 'text-[#9a6210]'}`} aria-hidden />
      <div className="min-w-0">
        <p className="font-semibold">{t(contactKey(c))}</p>
        {c.note && <p className="mt-0.5 leading-relaxed">“{c.note}”</p>}
        <p className="mt-0.5 text-[12px] text-soil-dark/65">{c.by} · {when(c.at)}</p>
      </div>
    </div>
  )
}

/** Ask the farmer something: the questions a case usually turns on as presses,
 *  and one line for anything else. The case waits for the answer and comes
 *  back with it, to the same desk. */
export function AskFarmer({ b, onChanged }: { b: CaseBundle; onChanged: () => void }) {
  const { t, lang } = useOT()
  const { say, complain } = useToast()
  const demo = useAuth().me?.is_demo === true
  const ready = useAsync(() => api.readyQuestions(lang), [lang], `readyQuestions:${lang}`)
  const [own, setOwn] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const waiting = (b.conversation ?? []).filter((m) => m.waiting)
  const full = waiting.length >= MAX_WAITING
  const ask = async (key: string, text?: string) => {
    setBusy(key)
    try {
      await api.askFarmer(b.case.id, key, lang, text, text ? noteLang(lang) : null)
      if (text) setOwn('')
      say(t('offAskSent'))
      onChanged()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const asked = new Set(waiting.map((m) => m.key))
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold">
        <MessageCircleQuestion className="h-5 w-5 text-[#2f6a39]" aria-hidden /> {t('offAskTitle')}
      </h2>
      <p className="mt-1 text-[14px] text-soil-dark/70">{t('offAskSub')}</p>
      {full ? (
        <p className="mt-3 flex items-center gap-2 rounded-2xl bg-[#fdf5e6] p-3.5 text-[14px] text-[#7a4f12]">
          <Hourglass className="h-4 w-4 shrink-0" aria-hidden /> {t('offAskFull')}
        </p>
      ) : (
        <>
          <ul className="mt-4 grid gap-2 sm:grid-cols-2">
            {(ready.data ?? []).map((q) => (
              <li key={q.key}>
                <button onClick={() => void ask(q.key)} disabled={demo || busy !== null || asked.has(q.key)}
                  className="flex h-full min-h-[48px] w-full items-center gap-2.5 rounded-2xl bg-[#f5f7f1] px-3.5 py-2 text-left text-[14px] leading-snug ring-1 ring-[#4b8b3b]/15 transition-colors hover:bg-[#e6eedb] disabled:opacity-50">
                  {busy === q.key ? <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
                    : asked.has(q.key) ? <Hourglass className="h-4 w-4 shrink-0 text-[#9a6210]" aria-hidden />
                      : q.kind === 'photo' ? <Camera className="h-4 w-4 shrink-0 text-[#2f6a39]" aria-hidden />
                        : <MessageCircleQuestion className="h-4 w-4 shrink-0 text-[#2f6a39]" aria-hidden />}
                  {q.text}
                </button>
              </li>
            ))}
          </ul>
          {/* The shared demo sees the questions; the way to send one is with the decision. */}
          {!demo && <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (own.trim()) void ask('own', own.trim()) }}>
            <label className="min-w-[14rem] flex-1 text-[13px] font-semibold text-soil-dark/80">
              {t('offAskOwn')}
              <input value={own} onChange={(e) => setOwn(e.target.value)} maxLength={300} className={DFIELD} />
            </label>
            <button type="submit" disabled={busy !== null || !own.trim()} className={DGO}>
              {busy === 'own' ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" aria-hidden />} {t('offAskSend')}
            </button>
          </form>}
        </>
      )}
    </Card>
  )
}

const CONTACTS = [
  ['call', 'reached', PhoneCall, 'offCalledSpoke'],
  ['call', 'no_answer', PhoneMissed, 'offCalledNone'],
  ['visit', 'reached', Sprout, 'offVisited'],
] as const

/** Write down a call or a visit. It was in nobody's record, so the next
 *  officer rang the same farmer to ask the same thing. */
export function ContactLog({ farmId, caseId, onDone }: { farmId: number; caseId?: number; onDone: () => void }) {
  const { t } = useOT()
  const { say, complain } = useToast()
  const [kind, setKind] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const save = async (i: number) => {
    setBusy(true)
    try {
      await api.addContact(farmId, { kind: CONTACTS[i][0], outcome: CONTACTS[i][1], note: note.trim() || null, case_id: caseId ?? null })
      say(t('offContactSaved'))
      setKind(null)
      setNote('')
      onDone()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="w-full">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[13px] font-medium text-soil-dark/70">{t('offContactTitle')}</span>
        {CONTACTS.map(([k, o, Icon, label], i) => (
          <button key={`${k}${o}`} disabled={busy} aria-pressed={kind === i}
            // Nothing was said on a call nobody took, so there is nothing to type.
            onClick={() => (o === 'no_answer' ? void save(i) : setKind(kind === i ? null : i))}
            className={`flex min-h-[40px] items-center gap-1.5 rounded-full px-3.5 text-[13px] font-semibold ring-1 transition-colors disabled:opacity-50 ${
              kind === i ? 'bg-[#e3efd9] text-leaf-deep ring-[#4b8b3b]/40' : 'bg-white text-soil-dark/85 ring-soil-dark/15 hover:bg-[#f8f6f0]'}`}>
            <Icon className="h-4 w-4" aria-hidden /> {t(label)}
          </button>
        ))}
      </div>
      {kind !== null && (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void save(kind) }}>
          <label className="min-w-[14rem] flex-1 text-[13px] font-semibold text-soil-dark/80">
            {t('offContactNote')}
            <input autoFocus value={note} onChange={(e) => setNote(e.target.value)} maxLength={400} className={DFIELD} />
          </label>
          <button type="submit" disabled={busy} className={DGO}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />} {t('offContactSave')}
          </button>
        </form>
      )}
    </div>
  )
}

const TREATED = [['yes', 'offRecYes'], ['partly', 'offRecPartly'], ['no', 'offRecNo']] as const
const HOW = [['improved', 'offFuBetter'], ['no_change', 'offFuSame'], ['got_worse', 'offFuWorse']] as const

/** The farmer's answer about the treatment, taken on the telephone. It goes
 *  the way their own tap would: "worse" puts a case on an expert's desk. */
export function RecordAnswer({ id, onDone }: { id: number; onDone: () => void }) {
  const { t } = useOT()
  const { say, complain } = useToast()
  const [treated, setTreated] = useState<Treated | null>(null)
  const [how, setHow] = useState<FollowUpSaid | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const save = async () => {
    if (!how) return
    setBusy(true)
    try {
      const r = await api.recordFollowup(id, { response: how, treated, note: note.trim() || null })
      say(r.case_id ? t('offRecCase', { id: r.case_id }) : t('offContactSaved'))
      onDone()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const pill = (on: boolean) => `min-h-[40px] rounded-full px-4 text-[14px] font-medium ring-1 transition-colors ${
    on ? 'bg-[#1d4a2c] text-white ring-[#1d4a2c]' : 'bg-white text-soil-dark/85 ring-soil-dark/15 hover:bg-[#f8f6f0]'}`
  return (
    <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
      <div role="group" aria-label={t('offRecTreated')}>
        <p className="text-[13px] font-semibold text-soil-dark/80">{t('offRecTreated')}</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {TREATED.map(([k, label]) => (
            <button key={k} onClick={() => setTreated(k)} aria-pressed={treated === k} className={pill(treated === k)}>{t(label)}</button>
          ))}
        </div>
      </div>
      <div role="group" aria-label={t('offRecNow')}>
        <p className="text-[13px] font-semibold text-soil-dark/80">{t('offRecNow')}</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {HOW.map(([k, label]) => (
            <button key={k} onClick={() => setHow(k)} aria-pressed={how === k} className={pill(how === k)}>{t(label)}</button>
          ))}
        </div>
      </div>
      <label className="text-[13px] font-semibold text-soil-dark/80 sm:col-span-2">
        {t('offContactNote')}
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={400} className={DAREA} />
      </label>
      <button onClick={() => void save()} disabled={busy || !how || !treated} className={`${DGO} justify-self-start`}>
        {busy && <Loader2 className="h-4 w-4 animate-spin" />} {t('offRecSave')}
      </button>
    </div>
  )
}

