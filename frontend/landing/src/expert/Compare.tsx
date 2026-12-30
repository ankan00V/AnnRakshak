// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { Check, HelpCircle, Loader2, MessageCircleQuestion, ScanSearch, X } from 'lucide-react'
import { api } from '../api/client'
import type { CaseBundle, Sign } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { Card } from '../ui/kit'
import { useToast } from '../ui/Toast'
import { useOT, type OT } from '../officer/lang'
import { MAX_WAITING } from './labels'

function signText(s: Sign, t: OT): string {
  switch (s.source) {
    case 'field': return `${s.text ?? ''} ${s.answer === 'yes' ? t('offYes') : t('offNo')}`
    case 'stage': return t('offSignStage', { stage: s.stage ?? '' })
    case 'weather': return s.text ?? t('offSignWeather', { days: s.days ?? 0, needed: s.needed ?? 0 })
    case 'nearby': return t('offSignNearby', { n: s.count ?? 0, km: s.km ?? 0 })
    case 'history': return t('offSignHistory')
    default: return s.text ?? ''
  }
}

/** The farmer's photo beside a known photo of each likely cause, with what
 *  speaks for and against each: the field check, the weather, the crop's age,
 *  the traps, what was confirmed nearby. No total is given and nothing is
 *  chosen. A cause with nothing on record says so. */
export default function Compare({ b, photo, chosen, onChoose, onAsked, children }: {
  b: CaseBundle; photo: string | undefined; chosen: string
  /** Put this label in the decision form; left out, there is no form to fill. */
  onChoose?: (target: string) => void
  onAsked: () => void
  /** The model's own notes, under the comparison. */
  children?: React.ReactNode
}) {
  const { t, lang } = useOT()
  const { say, complain } = useToast()
  const demo = useAuth().me?.is_demo === true
  const [busy, setBusy] = useState<string | null>(null)
  // A photo this server does not hold is said to be missing, not drawn broken.
  const [gone, setGone] = useState<string[]>([])
  const ev = b.evidence
  const candidates = ev?.candidates ?? []
  const mayAsk = b.case.status === 'open' && !b.advising && !demo
  const ask = async (key: string) => {
    setBusy(key)
    try {
      await api.askFarmer(b.case.id, key, lang)
      say(t('offAskSent'))
      onAsked()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const waiting = new Set((b.conversation ?? []).filter((m) => m.waiting).map((m) => m.key))
  const full = waiting.size >= MAX_WAITING
  const tile = 'aspect-[4/3] w-full rounded-2xl bg-[#eef3e6] object-cover'
  return (
    <Card className="p-5 lg:p-6">
      <h2 className="flex items-center gap-2 text-[17px] font-semibold">
        <ScanSearch className="h-5 w-5 text-[#2f6a39]" aria-hidden /> {t('offCompare')}
        {b.model.is_stub && <span className="rounded-full bg-[#fdf5e6] px-2.5 py-0.5 text-[12px] font-semibold text-[#9a6210]">{t('offDemoModel')}</span>}
      </h2>
      {candidates.length === 0 ? (
        <p className="mt-3 text-[14px] text-soil-dark/75">{t('offNoModelOutput')}</p>
      ) : (
        <>
          <p className="mt-1 text-[14px] text-soil-dark/70">{t('offCompareSub')}</p>
          <ul className="mt-4 grid gap-x-5 gap-y-6 min-[520px]:grid-cols-2 2xl:grid-cols-4">
            {/* Beside the others it is what they are compared with; on a phone
                there is no beside, and it is on the screen just above. */}
            <li className="hidden min-w-0 min-[520px]:block">
              {photo ? <img src={photo} alt="" className={tile} />
                : <div className={`${tile} flex items-center justify-center p-3 text-center text-[13px] text-soil-dark/65`}>{t('offNoPhoto')}</div>}
              <p className="mt-2.5 text-[16px] font-semibold leading-snug">{t('offFarmersPhoto')}</p>
            </li>
            {candidates.map((c) => {
              const on = chosen === c.target
              return (
                <li key={c.target} className="flex min-w-0 flex-col">
                  {c.photo && !gone.includes(c.target)
                    ? <img src={c.photo} alt={c.name} loading="lazy" onError={() => setGone((g) => [...g, c.target])}
                        className={`${tile} ${on ? 'ring-[3px] ring-[#4b8b3b]' : ''}`} />
                    : <div className={`${tile} flex items-center justify-center p-3 text-center text-[13px] text-soil-dark/65`}>{t('offNoReference')}</div>}
                  <div className="mt-2.5 flex items-baseline justify-between gap-2">
                    <h3 className="text-[16px] font-semibold leading-snug">{c.name}</h3>
                    {c.confidence != null && (
                      <span className="shrink-0 text-[13px] tabular-nums text-soil-dark/70">{t('offAiGives', { pct: Math.round(c.confidence * 100) })}</span>
                    )}
                  </div>
                  <p className="mt-1 text-[13px] leading-snug text-soil-dark/75">{c.signature}</p>
                  <ul className="mt-2.5 space-y-1.5">
                    {c.signs.map((s, i) => (
                      <li key={i} className="flex gap-2 text-[13px] leading-snug">
                        {s.supports
                          ? <Check className="mt-px h-4 w-4 shrink-0 text-[#2f6a39]" aria-label={t('offSignFor')} />
                          : <X className="mt-px h-4 w-4 shrink-0 text-[#b5381c]" aria-label={t('offSignAgainst')} />}
                        <span>{signText(s, t)}</span>
                      </li>
                    ))}
                    {c.signs.length === 0 && <li className="text-[13px] text-soil-dark/65">{t('offNoSigns')}</li>}
                  </ul>
                  {onChoose && (
                    <div className="mt-auto pt-3">
                      <button onClick={() => onChoose(c.target)} aria-pressed={on}
                        className={`flex min-h-[40px] items-center gap-1.5 rounded-full px-4 text-[13px] font-semibold ring-1 transition-colors ${
                          on ? 'bg-[#1d4a2c] text-white ring-[#1d4a2c]' : 'bg-white text-leaf-deep ring-[#4b8b3b]/35 hover:bg-[#eef6ea]'}`}>
                        {on && <Check className="h-4 w-4" aria-hidden />} {t(on ? 'offChosen' : 'offChooseThis')}
                      </button>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </>
      )}
      {mayAsk && (ev?.ask.length ?? 0) > 0 && (
        <div className="mt-5 border-t border-soil-dark/[0.07] pt-4">
          <h3 className="flex items-center gap-1.5 text-[14px] font-semibold"><HelpCircle className="h-4 w-4 text-[#2f6a39]" aria-hidden /> {t('offTellApart')}</h3>
          <ul className="mt-2 space-y-2">
            {ev!.ask.map((a) => (
              <li key={a.key} className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl bg-[#f5f7f1] p-3.5">
                <span className="min-w-[14rem] flex-1 text-[14px] leading-snug">
                  {a.question}
                  <span className="mt-0.5 block text-[13px] text-soil-dark/70">{t('offAskYesNo', { yes: a.yes, no: a.no })}</span>
                </span>
                <button onClick={() => void ask(a.key)} disabled={busy !== null || full || waiting.has(a.key)}
                  className="flex min-h-[40px] items-center gap-1.5 rounded-full bg-[#1d4a2c] px-4 text-[13px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50">
                  {busy === a.key ? <Loader2 className="h-4 w-4 animate-spin" /> : <MessageCircleQuestion className="h-4 w-4" aria-hidden />}
                  {t(waiting.has(a.key) ? 'offWaitingFarmer' : 'offAskTitle')}
                </button>
              </li>
            ))}
          </ul>
          {full && <p className="mt-2 text-[13px] text-soil-dark/75">{t('offAskFull')}</p>}
        </div>
      )}
      {children}
    </Card>
  )
}
