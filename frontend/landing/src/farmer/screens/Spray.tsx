// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Ban, ChevronDown, FileSearch, FlaskConical, HelpCircle, Info, Leaf, Loader2, Search, Sparkles, SprayCan } from 'lucide-react'
import { api } from '../../api/client'
import type { LabelVerdict } from '../../api/types'
import { useAsync } from '../../lib/hooks'
import { bcp47 } from '../../lib/i18n'
import { ListenButton, VoiceButton } from '../../ui/kit'
import { FarmerError } from '../ui'
import DemoNotice, { useReadOnlyFarm } from '../components/DemoNotice'
import { useFarmer } from '../FarmerContext'
import { useHome } from '../useHome'
import SprayTimes from '../components/SprayTimes'
import { PANEL } from '../tokens'

/** Six common bottles: the name printed on the label, which is what the check
 *  matches, and the same name written in the farmer's own script. A farmer
 *  who reads only Devanagari could not tell these chips apart. */
const QUICK = [
  ['Mancozeb', 'qcMancozeb'], ['Copper oxychloride', 'qcCopperOxychloride'], ['Emamectin', 'qcEmamectin'],
  ['Tricyclazole', 'qcTricyclazole'], ['Chlorantraniliprole', 'qcChlorantraniliprole'], ['Glyphosate', 'qcGlyphosate'],
] as const

export default function Spray() {
  const { farmId, lang, t } = useFarmer()
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [v, setV] = useState<LabelVerdict | null>(null)
  // The AI note loads after the verdict: 'loading' | a sentence | 'none' (asked, nothing usable came back).
  const [note, setNote] = useState<string | null>(null)
  const asked = useRef(0) // a note that arrives after a newer check is dropped
  const [error, setError] = useState<Error | null>(null)
  const home = useHome()
  const weather = useAsync(() => api.weather(farmId!, lang), [farmId, lang], ['weather', farmId!, lang].join(':'))
  const readOnly = useReadOnlyFarm() !== null
  const [logged, setLogged] = useState<string | null>(null)
  const [logFailed, setLogFailed] = useState(false)
  // A ref, not only state: two taps in one frame both see the old state, and
  // the second would log the same spray twice.
  const logging = useRef(false)
  const [logBusy, setLogBusy] = useState(false)
  const logSpray = async () => {
    if (logging.current) return
    logging.current = true
    setLogBusy(true)
    setLogFailed(false)
    // A reply for a product the farmer has since moved on from is dropped, not
    // shown under the new product's verdict.
    const id = asked.current
    try {
      const r = await api.logSpray(farmId!, v?.product ?? (q.trim() || null), lang)
      const c = r.check
      if (id !== asked.current) return
      setLogged(c && c.status !== 'good' ? `${t(`spray_${c.status}`)} — ${c.reasons_text ?? ''}. ${t('sprayLogged')}` : t('sprayLogged'))
    } catch {
      // Without signal the press used to do nothing at all; say it was not saved
      // and leave the button there to press again.
      if (id === asked.current) setLogFailed(true)
    } finally {
      logging.current = false
      setLogBusy(false)
    }
  }
  const current = home.data?.problems.find((p) => p.status === 'open' && p.name)
  // What the product is checked against: the latest diagnosis unless the farmer
  // picks another of this crop's problems, or none for the crop alone.
  const crop = home.data?.farm?.crop
  const choices = useAsync(
    () => (crop ? api.targets(lang, crop) : Promise.resolve([])), [lang, crop], ['targets', crop ?? '', lang].join(':'))
  const [picked, setPicked] = useState<string | null>(null)
  const latest = current?.target && !current.target.endsWith('_healthy') ? current.target : null
  const target = picked ?? latest ?? 'none'
  // The latest diagnosis is listed even before the crop's problems arrive, so
  // the picker never flashes "no specific problem" while they load.
  const listed = choices.data ?? (latest && current?.name ? [{ id: latest, name: current.name }] : [])
  const problems = listed
    .filter((c) => !c.id.endsWith('_healthy'))
    .sort((a, b) => (a.id === latest ? -1 : b.id === latest ? 1 : a.name.localeCompare(b.name)))

  // Language switched with a verdict on screen: check the same product again,
  // so the verdict and the AI note come back in the new language.
  const checked = useRef<string | null>(null)
  useEffect(() => {
    if (checked.current) void check(checked.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang])

  const check = async (text = q, against = target) => {
    if (!text.trim()) return
    setBusy(true)
    setError(null)
    try {
      const id = ++asked.current
      checked.current = text.trim()
      const verdict = await api.labelCheck(farmId!, text.trim(), lang, against)
      if (id !== asked.current) return
      setV(verdict)
      // A new product starts unlogged: the last one's "logged" is not this one's.
      setLogged(null)
      setLogFailed(false)
      setNote(verdict.note_available ? 'loading' : null)
      if (verdict.note_available) {
        api.labelNote(farmId!, text.trim(), lang, against)
          .then((r) => id === asked.current && setNote(r.suggestion ?? 'none'))
          .catch(() => id === asked.current && setNote('none'))
      }
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const waiting = v?.tone === 'unknown' && note === 'loading'

  // The answer this screen gives is only worth having when it is about a real
  // field: whether a product suits *your* crop, against *your* diagnosis, at a
  // dose for *your* plot. On the shared demonstration field there is no such
  // crop and no such diagnosis, so a verdict here would be a guess wearing the
  // clothes of advice — and this is the screen where a wrong answer is bought
  // at the counter and sprayed. The camera and the live check already stop
  // here; this was the one that did not.
  if (readOnly) return <DemoNotice />

  const tone = v ? TONE[v.tone in TONE ? v.tone : 'unknown'] : null

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_380px] xl:grid-cols-[minmax(0,1fr)_420px]">
      <div className="min-w-0 space-y-6">
        <section className={`${PANEL} p-5 lg:p-6`}>
          {/* What the product is checked against: the latest diagnosis by
              default, any other problem of this crop, or the crop alone. */}
          <div className="rounded-[20px] bg-[#f5f7f1] p-2.5">
            <div className="flex items-center gap-3">
              <span className="h-12 w-12 shrink-0 overflow-hidden rounded-2xl bg-[#e3efd9]">
                {target === latest && current?.image_url
                  ? <img src={current.image_url} alt="" className="h-full w-full object-cover" />
                  : <span className="flex h-full w-full items-center justify-center text-[#2f6a39]"><Leaf className="h-6 w-6" aria-hidden /></span>}
              </span>
              <span className="min-w-0">
                <label htmlFor="spray-target" className="block text-[14px] font-medium text-soil-dark/80">{t('forProblem')}</label>
                {!latest && home.data && <span className="block text-[13px] text-soil-dark/65">{t('noDiagnosisYet')}</span>}
              </span>
            </div>
            <span className="relative mt-2.5 block">
              <select
                id="spray-target"
                value={target}
                onChange={(e) => {
                  setPicked(e.target.value)
                  // a verdict on screen is for the old choice: check it again
                  if (checked.current) void check(checked.current, e.target.value)
                }}
                disabled={!home.data}
                className="min-h-[48px] w-full appearance-none rounded-xl bg-white py-2 pl-3 pr-9 text-[16px] font-semibold leading-snug ring-1 ring-soil-dark/10 focus:outline-none focus:ring-2 focus:ring-[#2f6a39]"
              >
                {problems.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}{p.id === latest ? ` (${t('latestDiagnosis')})` : ''}
                  </option>
                ))}
                <option value="none">{t('checkCropOnly')}</option>
              </select>
              <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-soil-dark/60" aria-hidden />
            </span>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault()
              check()
            }}
            className="mt-5"
          >
            <label className="block text-[17px] font-semibold" htmlFor="spray-product">{t('sprayAsk')}</label>
            <div className="mt-3 flex gap-2">
              <div className="relative min-w-0 flex-1">
                <Search className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-soil-dark/50" aria-hidden />
                <input
                  id="spray-product"
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder={t('productName')}
                  className="min-h-[56px] w-full rounded-full bg-[#f5f7f1] pl-12 pr-4 text-[16px] ring-1 ring-soil-dark/10 placeholder:text-soil-dark/70 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]"
                />
              </div>
              <VoiceButton lang={lang} label={t('speak')} recordingLabel={t('recording')} onText={(txt) => {
                setQ(txt)
                check(txt)
              }} />
            </div>
            <button type="submit" disabled={busy || !q.trim()}
              className="mt-3 flex min-h-[56px] w-full items-center justify-center gap-2 rounded-full bg-[#2f6a39] text-[17px] font-semibold text-white shadow-[0_12px_24px_-14px_rgba(29,74,44,0.8)] transition-colors hover:bg-[#2a5f33] disabled:opacity-50 disabled:shadow-none">
              {busy ? <Loader2 className="h-5 w-5 animate-spin" aria-hidden /> : <FlaskConical className="h-5 w-5" aria-hidden />}
              {t('check')}
            </button>
          </form>

          <p className="mt-5 text-[14px] text-soil-dark/75">{t('sprayCommon')}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {QUICK.map(([p, key]) => (
              <button key={p} onClick={() => {
                setQ(p)
                check(p)
              }} className="flex min-h-[44px] flex-col items-start justify-center rounded-2xl bg-white px-4 py-1.5 text-left text-[15px] font-medium leading-tight ring-1 ring-soil-dark/15 transition-colors hover:bg-[#f5f7f1] active:bg-[#eef3e6]">
                <span lang={lang === 'en' ? undefined : bcp47(lang)}>{t(key)}</span>
                {/* The label's own spelling as well, to match against the bottle. */}
                {t(key) !== p && <span lang="en" className="text-[13px] font-normal text-soil-dark/75">{p}</span>}
              </button>
            ))}
          </div>
        </section>

        {error && <FarmerError error={error} />}

        {/* One live region that stays mounted, so a farmer who asked by voice
            hears the verdict come back, the AI note when it follows, and a
            failed save. Nothing inside is role=alert: an alert in here is
            read twice, once by itself and once by this region. */}
        <div aria-live="polite" className="space-y-6 empty:hidden">
          {/* An unknown product: the AI note is the useful part, so the card waits
              for it and both appear together. A veto never waits. */}
          {waiting && (
            <section className={`${PANEL} flex items-center gap-3 p-5 text-[15px] text-soil-dark/75 animate-fadein`}>
              <Loader2 className="h-5 w-5 shrink-0 animate-spin text-ochre" aria-hidden />
              {t('aiNoteLoading')}
            </section>
          )}

          {v && tone && !waiting && (
            <section className={`rounded-[28px] p-5 animate-fadein lg:p-6 ${tone.box}`}>
              <div className="flex items-start gap-3">
                <span className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl ${tone.icon}`}>
                  {/* No shield and no tick for "no objection": the same green
                      shield-tick means "all clear" on Home and Alerts, and a
                      farmer at the dealer's counter reads it as "approved".
                      A search that found nothing against it is what it is. */}
                  {v.tone === 'stop' ? <Ban className="h-7 w-7" aria-hidden />
                    : v.tone === 'caution' ? <AlertTriangle className="h-7 w-7" aria-hidden />
                    : v.tone === 'unknown' ? <HelpCircle className="h-7 w-7" aria-hidden />
                    : <FileSearch className="h-7 w-7" aria-hidden />}
                </span>
                <div className="min-w-0 flex-1">
                  <h2 lang={v.title && v.in_english ? 'en' : undefined} className="text-[22px] font-semibold leading-tight">
                    {v.title ?? (v.tone === 'stop' ? t('vetoTitle') : v.tone === 'caution' ? t('cautionTitle') : v.tone === 'unknown' ? t('unknownTitle') : t('noObjectionTitle'))}
                  </h2>
                  {v.product && <p className={`mt-1 text-[14px] ${tone.sub}`}>{v.product}</p>}
                  {/* A kitchen preparation has no printed label to decide its dose:
                      the card's recipe and strength do. */}
                  {!v.is_veto && <p className={`mt-1 text-[14px] font-medium ${tone.sub}`}>{t(v.homemade ? 'homemadeNotApproval' : 'noObjectionNotApproval')}</p>}
                </div>
                <ListenButton text={v.message} lang={v.in_english ? 'en' : lang} label={t('listen')} stopLabel={t('stop')} compact tone={v.tone === 'stop' ? 'light' : 'dark'} />
              </div>
              <p className="mt-4 text-[16px] leading-relaxed" lang={v.in_english ? 'en' : undefined}>{v.message}</p>
              {v.in_english && <p className={`mt-2 text-[13px] ${tone.sub}`}>{t('sprayInEnglish')}</p>}
              {note && (
                <div className={`mt-4 rounded-[20px] p-4 ${v.tone === 'stop' ? 'bg-white/10' : 'bg-white/80'}`}>
                  <p className={`flex items-center gap-1.5 text-[13px] font-semibold ${tone.sub}`}>
                    <Sparkles className="h-4 w-4" aria-hidden /> {t('aiNote')}
                  </p>
                  {note === 'loading' ? (
                    <p className={`mt-1.5 flex items-center gap-2 text-[14px] ${tone.sub}`}>
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {t('aiNoteLoading')}
                    </p>
                  ) : note === 'none' ? (
                    <p className={`mt-1.5 text-[14px] ${tone.sub}`}>{t('aiNoteNone')}</p>
                  ) : (
                    <p className="mt-1.5 text-[15px] leading-snug">{note}</p>
                  )}
                </div>
              )}
              {!v.is_veto && (
                logged
                  ? <p className="mt-4 rounded-[20px] bg-white/80 p-3.5 text-[15px] text-leaf-deep">{logged}</p>
                  : <button onClick={logSpray} disabled={logBusy} aria-busy={logBusy || undefined}
                      className="mt-4 flex min-h-[52px] w-full items-center justify-center gap-2 rounded-full bg-[#2f6a39] text-[16px] font-semibold text-white hover:bg-[#2a5f33] motion-safe:active:scale-[0.98] active:brightness-95 disabled:opacity-60">
                      {logBusy ? <Loader2 className="h-5 w-5 animate-spin" aria-hidden /> : <SprayCan className="h-5 w-5" aria-hidden />} {t('sprayingNow')}
                    </button>
              )}
              {logFailed && !logged && (
                <p className={`mt-3 text-[15px] font-medium ${v.tone === 'stop' ? 'text-white' : 'text-ember'}`}>{t('notSaved')}</p>
              )}
            </section>
          )}
        </div>
      </div>

      <aside className="min-w-0 space-y-6">
        {weather.data && <SprayTimes v={weather.data} toCheck={false} />}
        <section className={`${PANEL} flex items-start gap-3 p-5`}>
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#e3efd9] text-[#2f6a39]">
            <Info className="h-6 w-6" aria-hidden />
          </span>
          <p className="text-[15px] leading-relaxed text-soil-dark/85">{t('neverSafeNote')}</p>
        </section>
      </aside>
    </div>
  )
}

/** How a verdict looks: a refusal is the loudest thing on the screen. */
const TONE = {
  stop: { box: 'bg-[#9a2f17] text-white', icon: 'bg-white/15 text-white', sub: 'text-white/80' },
  unknown: { box: 'bg-[#fbf0dc] text-soil-dark ring-1 ring-ochre/30', icon: 'bg-[#f6e2bb] text-[#8a5a17]', sub: 'text-soil-dark/70' },
  // A registered use the card itself warns about (a neonicotinoid on whitefly).
  caution: { box: 'bg-[#fbe5bd] text-soil-dark ring-2 ring-[#c98a1e]/40', icon: 'bg-[#f6d08a] text-[#7a4f12]', sub: 'text-soil-dark/75' },
  // Neutral, not green: "no objection found" is not an approval.
  ok: { box: 'bg-white text-soil-dark ring-1 ring-soil-dark/15', icon: 'bg-[#eeeae0] text-soil-dark/80', sub: 'text-soil-dark/70' },
} as const
