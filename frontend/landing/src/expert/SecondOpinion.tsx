// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { Hourglass, Loader2, Send, Users } from 'lucide-react'
import { api } from '../api/client'
import type { CaseBundle } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { Card } from '../ui/kit'
import { useToast } from '../ui/Toast'
import { useOT } from '../officer/lang'
import { DAREA, DFIELD, DGO, DQUIET, LabelSelect } from './labels'

/** A colleague's view of a hard case, asked for and read here. The case stays
 *  on this desk and the decision stays this officer's. */
export function SecondOpinion({ b, onChanged }: { b: CaseBundle; onChanged: () => void }) {
  const { t, lang } = useOT()
  const { say, complain } = useToast()
  const { me } = useAuth()
  const demo = me?.is_demo === true
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  // Asked of the one reading: they answer it in its own form (GiveOpinion).
  const rows = (b.opinions ?? []).filter((o) => o.answered_at || o.adviser_id !== me?.id)
  const waiting = (b.opinions ?? []).some((o) => !o.answered_at && !o.overdue)
  const open = b.case.status === 'open'
  if (!open && rows.length === 0) return null
  const ask = async () => {
    setBusy(true)
    try {
      await api.askColleague(b.case.id, note.trim() || null, lang)
      setNote('')
      say(t('offOpinionSent'))
      onChanged()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold">
        <Users className="h-5 w-5 text-[#2f6a39]" aria-hidden /> {t('offOpinionTitle')}
      </h2>
      {rows.length > 0 && (
        <ul className="mt-3 space-y-2">
          {rows.map((o) => (
            <li key={o.id} className={`rounded-2xl p-3.5 ${o.answered_at ? 'bg-[#eef6ea]' : 'bg-[#fdf5e6]'}`}>
              {o.answered_at ? (
                <>
                  <p className="text-[15px] font-semibold">{o.adviser}: {o.name}</p>
                  {o.reply && <p className="mt-1 text-[14px] leading-relaxed">“{o.reply}”</p>}
                </>
              ) : (
                <p className="flex items-center gap-2 text-[14px] font-medium text-[#7a4f12]">
                  <Hourglass className="h-4 w-4 shrink-0" aria-hidden /> {t('offOpinionWaiting', { name: o.adviser })}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
      {open && !waiting && !demo && (b.may_ask_colleague ? (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void ask() }}>
          <label className="min-w-[14rem] flex-1 text-[13px] font-semibold text-soil-dark/80">
            {t('offOpinionNote')}
            <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={400} className={DFIELD} />
          </label>
          <button type="submit" disabled={busy} className={DQUIET}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" aria-hidden />} {t('offOpinionAsk')}
          </button>
        </form>
      ) : <p className="mt-2 text-[14px] text-soil-dark/70">{t('offOpinionNone')}</p>)}
      {open && <p className="mt-2 text-[13px] text-soil-dark/65">{t('offOpinionStays')}</p>}
    </Card>
  )
}

/** The other side of it: a colleague asked for this officer's view. They read
 *  the case, say what they see, and the case goes back to its own desk. */
export function GiveOpinion({ b, onSent }: { b: CaseBundle; onSent: () => void }) {
  const { t, lang } = useOT()
  const { say, complain } = useToast()
  const [label, setLabel] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const { me } = useAuth()
  const asked = (b.opinions ?? []).find((o) => !o.answered_at && o.adviser_id === me?.id)
  if (!asked) return null
  const send = async () => {
    setBusy(true)
    try {
      await api.giveOpinion(b.case.id, asked.id, label, note.trim() || null, lang)
      say(t('offAdviseThanks', { name: asked.asked_by }))
      onSent()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card className="space-y-4 p-5 ring-2 ring-[#4b8b3b]/30 lg:p-6">
      <div>
        <h2 className="text-[20px] font-semibold tracking-tight">{t('offAdviseTitle', { name: asked.asked_by })}</h2>
        {asked.note && <p className="mt-2 rounded-2xl bg-[#fdf5e6] p-3.5 text-[15px] leading-relaxed">“{asked.note}”</p>}
        <p className="mt-2 text-[14px] text-soil-dark/70">{t('offAdviseSub', { name: asked.asked_by })}</p>
      </div>
      <LabelSelect b={b} value={label} onChange={setLabel}
        words={{ title: 'offAdviseLabel', choose: 'offChooseDiagnosis', healthy: 'offHealthyOption' }} />
      <label className="block text-[13px] font-semibold text-soil-dark/80">
        {t(label === 'other' ? 'offWhatIsIt' : 'offAdviseNote')}
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={400} className={DAREA} />
      </label>
      <button onClick={() => void send()} disabled={busy || !label || (label === 'other' && !note.trim())} className={`${DGO} min-h-[52px] w-full`}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" aria-hidden />} {t('offAdviseSend')}
      </button>
    </Card>
  )
}
