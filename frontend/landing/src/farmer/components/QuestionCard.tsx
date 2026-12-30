// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useRef, useState } from 'react'
import { Camera, CheckCircle2, Loader2, MessageCircleQuestion, Send } from 'lucide-react'
import { api, ApiError } from '../../api/client'
import type { FarmerQuestion } from '../../api/types'
import { shrink } from '../../lib/image'
import { ListenButton, VoiceButton } from '../../ui/kit'
import { useFarmer } from '../FarmerContext'
import { FIELD, PANEL, PRESS, PRIMARY, SECONDARY } from '../tokens'
import { useReadOnlyFarm } from './DemoNotice'

/** The officer has asked something, and the case waits on it: the question in
 *  the farmer's own language, read aloud, and one press, a photo or their
 *  voice to answer it. It is sent at once; there is nothing to fill in. */
export default function QuestionCard({ q, onDone }: { q: FarmerQuestion; onDone: () => void }) {
  const { t, lang } = useFarmer()
  const readOnly = useReadOnlyFarm() !== null
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [picked, setPicked] = useState<string | null>(null)
  const [words, setWords] = useState('')
  const [photo, setPhoto] = useState<{ blob: Blob; url: string } | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const alive = useRef(true)
  const shown = useRef<string | null>(null)
  useEffect(() => () => {
    alive.current = false
    if (shown.current) URL.revokeObjectURL(shown.current)
  }, [])

  // It is read here, wherever "here" is: the officer is told it was opened, and
  // does not ring a farmer who has gone to the field to look.
  useEffect(() => {
    if (!readOnly && navigator.onLine) void api.questionSeen(q.problem_id, q.id).catch(() => undefined)
  }, [q.problem_id, q.id, readOnly])

  const take = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setBusy(true)
    const small = await shrink(f)   // a phone that cannot make it smaller sends it whole
    if (!alive.current) return
    if (shown.current) URL.revokeObjectURL(shown.current)
    shown.current = URL.createObjectURL(small)
    setPhoto({ blob: small, url: shown.current })
    setBusy(false)
  }

  const send = async (said: { answer?: string; text?: string; photo?: Blob | null }) => {
    setBusy(true)
    setFailed(false)
    try {
      await api.answerQuestion(q.problem_id, q.id, lang, said)
      setDone(t('qSent'))
      setTimeout(onDone, 1800)
    } catch (e) {
      // Answered from another phone, or the officer has decided since: there is
      // nothing left to send, and "did not save" would have them try all day.
      if (e instanceof ApiError && (e.status === 409 || e.status === 404)) {
        setDone(t('qClosed'))
        setTimeout(onDone, 2500)
      } else setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  const press = (key: string) => {
    setPicked(key)
    setFailed(false)
    // "Yes, I sprayed" helps the officer only with the name of what it was.
    if (!(q.wants_words && key === 'yes')) void send({ answer: key })
  }
  const naming = q.wants_words && picked === 'yes'
  const spin = <Loader2 className="h-5 w-5 motion-safe:animate-spin" aria-hidden />

  return (
    <section className={`${PANEL} p-5 ring-2 ring-[#4b8b3b]/35`}>
      <div className="flex items-start gap-3">
        <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[#e3efd9] text-[#2f6a39]">
          <MessageCircleQuestion className="h-6 w-6" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[14px] text-soil-dark/75">{t('qFrom').replace('{name}', q.asked_by)}</p>
          <h2 className="mt-0.5 text-[19px] font-semibold leading-snug text-balance">{q.question}</h2>
        </div>
        <ListenButton text={q.question} lang={lang} label={t('listen')} stopLabel={t('stop')} compact tone="light" />
      </div>

      {done ? (
        <p role="status" className="mt-4 flex items-center gap-2 text-[16px] font-semibold text-leaf-deep">
          <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden /> {done}
        </p>
      ) : readOnly ? (
        <p className="mt-4 text-[14px] text-soil-dark/75">{t('demoReadOnlyShort')}</p>
      ) : (
        <div className="mt-4 space-y-3">
          {q.kind === 'photo' && (
            <>
              {photo && <img src={photo.url} alt="" className="max-h-64 w-full rounded-[20px] object-cover" />}
              <input ref={file} type="file" accept="image/*" capture="environment" className="hidden"
                aria-label={t('qTakePhoto')} onChange={(e) => { void take(e) }} />
              {photo ? (
                <>
                  <button onClick={() => void send({ photo: photo.blob })} disabled={busy} className={PRIMARY}>
                    {busy ? spin : <Send className="h-5 w-5" aria-hidden />} {t('qSendPhoto')}
                  </button>
                  <button onClick={() => file.current?.click()} disabled={busy} className={`${SECONDARY} w-full`}>
                    <Camera className="h-5 w-5" aria-hidden /> {t('reportPhotoChange')}
                  </button>
                </>
              ) : (
                <button onClick={() => file.current?.click()} disabled={busy} className={PRIMARY}>
                  {busy ? spin : <Camera className="h-5 w-5" aria-hidden />} {t('qTakePhoto')}
                </button>
              )}
            </>
          )}

          {q.kind === 'choice' && (
            <div className={`grid gap-2 ${q.choices.length === 2 ? 'grid-cols-2' : 'sm:grid-cols-3'}`}>
              {q.choices.map((c) => (
                <button key={c.key} onClick={() => press(c.key)} disabled={busy} aria-pressed={picked === c.key}
                  className={`flex min-h-[52px] items-center justify-center rounded-[20px] px-4 py-2 text-[16px] font-semibold leading-snug ring-1 transition-colors ${PRESS} ${
                    picked === c.key ? 'bg-[#2f6a39] text-white ring-[#2f6a39]' : 'bg-[#eef3e6] text-leaf-deep ring-[#4b8b3b]/20 hover:bg-[#e6eedb]'}`}>
                  {busy && picked === c.key ? spin : c.text}
                </button>
              ))}
            </div>
          )}

          {(q.kind === 'words' || naming) && (
            <>
              <label className="block text-[15px] font-medium text-soil-dark/85">
                {t(naming ? 'qWhich' : 'qWords')}
                <span className="flex items-end gap-2">
                  <textarea value={words} onChange={(e) => setWords(e.target.value)} rows={naming ? 1 : 2} maxLength={500}
                    className={`${FIELD} py-3`} />
                  <VoiceButton lang={lang} label={t('speak')} recordingLabel={t('recording')} compact
                    onText={(said) => setWords((w) => (w ? `${w} ${said}` : said))} />
                </span>
              </label>
              {/* Not knowing the name is an answer too: "yes" still goes. */}
              <button onClick={() => void send({ answer: naming ? 'yes' : undefined, text: words.trim() || undefined })}
                disabled={busy || (!naming && !words.trim())} className={PRIMARY}>
                {busy ? spin : <Send className="h-5 w-5" aria-hidden />} {t('qSend')}
              </button>
            </>
          )}
          {failed && <p role="alert" className="text-[15px] font-medium text-ember">{t('notSaved')}</p>}
        </div>
      )}
    </section>
  )
}
