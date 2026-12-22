import { useMemo, useRef, useState } from 'react'
import { CheckCircle2, FileText, History, Loader2, Megaphone, Plus, Search, Send } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import type { AdvisoryDraft, AdvisoryPreview, Lang } from '../../api/types'
import { useAuth } from '../../auth/AuthContext'
import { useAsync } from '../../lib/hooks'
import { MAIN, SIDE, SPLIT } from '../../ui/layout'
import { Card, Pill } from '../../ui/kit'
import { CardHead, OutlookPanel, PageHead, Panel, PanelBone, targetName } from '../panels'
import { OError, useOT } from '../lang'
import { noteLang } from '../../expert/ExpertConsole'

// Every language the app sends in. This list was three, so an officer could
// check the Marathi, Hindi and English of what they were about to send and had
// no way to read the Tamil or the Bengali a farmer would actually get.
import { LANGS as APP_LANGS } from '../../lib/i18n'

/** "Tamil, Bengali" — the languages a note went out in as written. */
const langNames = (codes: string[]) =>
  codes.map((c) => APP_LANGS.find((l) => l.code === c)?.label ?? c).join(', ')

/** Maharashtra has issued pest advisories this way since CROPSAP (2009-10):
 *  surveillance comes in, an officer decides, and a location-specific advisory
 *  goes out to the farmers it concerns. This is that step.
 *
 *  Nothing is sent until the officer has seen the farm count, the districts and
 *  the exact words in every language. */
export default function Advisories() {
  const [params] = useSearchParams()
  const { me } = useAuth()
  const { t, tn, date, lang: myLang } = useOT()
  const outlook = useAsync(() => api.outlook(myLang), [myLang])
  const history = useAsync(() => api.advisoryHistory(myLang), [myLang])
  const options = useAsync(() => api.authOptions('en'), [])

  const [crop, setCrop] = useState(params.get('crop') ?? 'rice')
  const [target, setTarget] = useState(params.get('target') ?? '')
  const [districts, setDistricts] = useState<string[]>([])
  const [kind, setKind] = useState<'advisory' | 'inspection'>('advisory')
  // Medium unless the officer chooses: high texts and emails every farm it
  // reaches, and the preview says so before anything is sent.
  const [level, setLevel] = useState<'low' | 'medium' | 'high'>('medium')
  const [note, setNote] = useState('')
  const [audience, setAudience] = useState<'all' | 'alerted' | 'nearby' | 'stage'>('alerted')
  // The preview opens in the officer's own language: the first thing they
  // check is whether it says what they meant.
  const [lang, setLang] = useState<Lang>(myLang)
  // Each answer is kept with the draft it was for, and shown only while the
  // form still says that: a preview of last draft's farm count, under a
  // changed one, would have the officer confirm a send nobody previewed.
  const [previewOf, setPreviewOf] = useState<{ draft: string; preview: AdvisoryPreview } | null>(null)
  const [busy, setBusy] = useState(false)
  const [sentOf, setSentOf] = useState<{
    draft: string; sent: number; skipped: number; capped: number; night: boolean; untranslated: Lang[]
  } | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const formRef = useRef<HTMLDivElement>(null)
  const [allSent, setAllSent] = useState(false)

  /* The outlook says what is building; this turns a row of it into the
     advisory about it. It used to be two screens' worth of copying a disease
     name from a table into a dropdown by hand. */
  const draftFrom = (r: { crop: string; target: string }) => {
    setCrop(r.crop)
    setTarget(r.target)
    formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const draft: AdvisoryDraft = useMemo(
    () => ({ target, crop, districts, kind, level, note: note || null, audience, note_lang: noteLang(myLang) }),
    [target, crop, districts, kind, level, note, audience, myLang])

  /* Every problem this crop can have, with the farms the risk engine has
     already flagged for each. The comment here used to promise the knowledge
     base "otherwise" and the code never asked it: the list was the outlook's
     own rows, so an officer on a quiet week opened this screen, found an empty
     dropdown and could issue nothing at all. That is the week the lever matters
     — a scout's report, the next district's telephone call, a warning that has
     to go out before the first case does. The office asks for the crop's whole
     list now, and what is building sorts to the top of it instead of being the
     whole of it. */
  const choices = useAsync(() => api.advisoryTargets(crop, myLang), [crop, myLang], `advisory-targets:${crop}:${myLang}`)
  const targets = choices.data ?? []
  const building = targets.filter((t) => t.alerted > 0)
  const quiet = targets.filter((t) => t.alerted === 0)

  // The whole draft, level included: the preview says whether a high advisory
  // will text and email every farm it reaches.
  const draftKey = JSON.stringify(draft)
  const preview = previewOf?.draft === draftKey ? previewOf.preview : null
  const sent = sentOf?.draft === draftKey ? sentOf : null

  const look = async () => {
    if (!target) return
    setBusy(true)
    setError(null)
    const forDraft = draftKey
    try {
      setPreviewOf({ draft: forDraft, preview: await api.advisoryPreview(draft) })
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const send = async () => {
    setBusy(true)
    setError(null)
    try {
      const forDraft = draftKey
      const r = await api.issueAdvisory(draft)
      setSentOf({ draft: forDraft, sent: r.sent, skipped: r.skipped, capped: r.capped ?? 0,
        night: !!r.held_until_morning, untranslated: r.note_untranslated ?? [] })
      setPreviewOf(null)
      history.reload()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  /* The districts this officer actually covers. It used to be the list from
     /auth/options, which is the IMD rainfall map — 36 Maharashtra districts —
     so an officer at KVK Kapurthala could not pick Kapurthala to advise into.
     Their own coverage is both the right list and a shorter one; the rainfall
     map stays behind it for an account with no districts recorded. */
  const allDistricts: string[] = me?.profile?.districts?.length
    ? me.profile.districts
    : options.data?.districts ?? []

  return (
    <>
      <PageHead title={t('offAdvisories')} purpose={t('offAdvPurpose')}>
        <button onClick={() => formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
          className="flex min-h-[44px] items-center gap-2 rounded-full bg-[#1d4a2c] px-5 text-[15px] font-semibold text-white shadow-sm hover:bg-[#245a35]">
          <Plus className="h-5 w-5" aria-hidden /> {t('offIssueAdvisory')}
        </button>
      </PageHead>
      <div className={`gap-5 ${SPLIT}`}>
      <div ref={formRef} className={`scroll-mt-24 ${MAIN}`}>
      <Card className="p-5 lg:p-6">
        <CardHead icon={Megaphone} title={t('offIssueAdvisory')} sub={t('offIssueSub')} />

        <div className="mt-4 grid sm:grid-cols-2 gap-3">
          <label className="block text-[13px] font-semibold text-soil-dark/80">
            {t('offCrop')}
            <select value={crop} onChange={(e) => { setCrop(e.target.value); setTarget('') }}
              className="mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
              {['rice', 'maize', 'cotton', 'soybean'].map((c) => <option key={c} value={c}>{t(`crop_${c}`)}</option>)}
            </select>
          </label>

          <label className="block text-[13px] font-semibold text-soil-dark/80">
            {t('offProblem')}
            {/* "Already alerted" is the right audience while something is
                building, and nobody at all for a problem the engine has not
                flagged — so a warning that arrives before the engine does moves
                to the stage the problem attacks, rather than previewing as a
                count of zero with no reason given. The audience cards are right
                below, so the officer sees it move and can move it back. */}
            <select value={target}
              onChange={(e) => {
                const next = e.target.value
                setTarget(next)
                if (audience === 'alerted' && !targets.some((t) => t.target === next && t.alerted > 0)) setAudience('stage')
              }}
              className="mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
              <option value="">{choices.loading ? t('offLoading') : t('offChoose')}</option>
              {building.length > 0 && (
                <optgroup label={t('offRisingNow')}>
                  {building.map((x) => (
                    <option key={x.target} value={x.target}>{x.name} — {tn('offFarmsAlerted', x.alerted)}</option>
                  ))}
                </optgroup>
              )}
              {quiet.length > 0 && (
                <optgroup label={building.length > 0 ? t('offAnythingElse') : t('offAnything')}>
                  {quiet.map((x) => (
                    <option key={x.target} value={x.target}>{x.name}</option>
                  ))}
                </optgroup>
              )}
            </select>
            {choices.error && (
              <span className="mt-1 block text-[12px] font-normal text-ember">{t('offListNotLoaded')}</span>
            )}
          </label>
        </div>

        <fieldset className="mt-4">
          {/* None picked is every district on this officer's post — the
              server holds an advisory to them — never "the whole state". */}
          <legend className="text-[13px] font-semibold text-soil-dark/80">{t('offDistricts')} <span className="font-normal text-soil-dark/70">{t('offNoneAllMine')}</span></legend>
          <div className="mt-2 flex max-h-40 flex-wrap gap-1.5 overflow-y-auto rounded-2xl bg-[#f8f6f0] p-2.5 ring-1 ring-soil-dark/10">
            {allDistricts.length === 0 && <span className="text-[13px] text-soil-dark/70">{t('offLoadingDistricts')}</span>}
            {allDistricts.map((d: string) => {
              const on = districts.includes(d)
              return (
                <button key={d} type="button"
                  onClick={() => setDistricts((s) => on ? s.filter((x) => x !== d) : [...s, d])}
                  aria-pressed={on}
                  className={`rounded-full px-3 py-1.5 text-[13px] font-medium ring-1 transition-colors ${on
                    ? 'bg-[#1d4a2c] text-white ring-[#1d4a2c]' : 'bg-white text-soil-dark/80 ring-soil-dark/15 hover:ring-[#4b8b3b]/50'}`}>
                  {d}
                </button>
              )
            })}
          </div>
        </fieldset>

        <fieldset className="mt-4">
          <legend className="text-[13px] font-semibold text-soil-dark/80">{t('offWhoItReaches')}</legend>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {([
              ['alerted', t('offAudAlerted'), t('offAudAlertedWhy')],
              ['nearby', t('offAudNearby'), t('offAudNearbyWhy')],
              ['stage', t('offAudStage'), t('offAudStageWhy')],
              ['all', t('offAudAll'), t('offAudAllWhy')],
            ] as const).map(([k, label, why]) => (
              <button key={k} type="button" onClick={() => setAudience(k)}
                aria-pressed={audience === k}
                className={`rounded-2xl px-3.5 py-2.5 text-left ring-1 transition-colors ${audience === k
                  ? 'bg-[#e3efd9] ring-[#4b8b3b]/50' : 'bg-white ring-soil-dark/10 hover:ring-[#4b8b3b]/40'}`}>
                <span className="block text-[14px] font-semibold">{label}</span>
                <span className="block text-[12px] text-soil-dark/70">{why}</span>
              </button>
            ))}
          </div>
        </fieldset>

        <div className="mt-4 grid sm:grid-cols-2 gap-3">
          <label className="block text-[13px] font-semibold text-soil-dark/80">
            {t('offKind')}
            <select value={kind} onChange={(e) => setKind(e.target.value as 'advisory' | 'inspection')}
              className="mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
              <option value="advisory">{t('offKindAdvisory')}</option>
              <option value="inspection">{t('offKindInspection')}</option>
            </select>
          </label>
          <label className="block text-[13px] font-semibold text-soil-dark/80">
            {t('offLevel')}
            <select value={level} onChange={(e) => setLevel(e.target.value as 'low' | 'medium' | 'high')}
              className="mt-1.5 w-full min-h-[46px] rounded-2xl bg-[#f8f6f0] px-3.5 text-[14px] font-normal text-soil-dark ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
              {(['high', 'medium', 'low'] as const).map((l) => (
                <option key={l} value={l}>{t(l === 'high' ? 'offRiskHigh' : l === 'medium' ? 'offRiskMedium' : 'offRiskLow')}</option>
              ))}
            </select>
          </label>
        </div>

        <label className="mt-4 block text-[13px] font-semibold text-soil-dark/80">
          {t('offYourNote')}
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={400}
            placeholder={t('offNotePlaceholder')}
            className="mt-1.5 w-full rounded-2xl bg-[#f8f6f0] px-3.5 py-2.5 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]" />
        </label>

        {error && <div className="mt-3"><OError error={error} /></div>}

        {sent ? (
          <div className={`mt-4 rounded-2xl p-4 ${sent.sent > 0 ? 'bg-[#eef6ea]' : 'bg-[#f8f6f0]'}`}>
            <p className={`flex items-center gap-2 font-semibold ${sent.sent > 0 ? 'text-leaf-deep' : 'text-soil-dark/80'}`}>
              <CheckCircle2 className="w-5 h-5" /> {sent.sent > 0 ? tn('offSentTo', sent.sent) : t('offSentNone')}
            </p>
            <p className="mt-1 text-[13px] text-soil-dark/70">
              {t(sent.night ? 'offSentNight' : 'offSentNow')}
            </p>
            {sent.capped > 0 && (
              <p className="mt-1 text-[13px] text-soil-dark/70">{tn('offCapped', sent.capped)}</p>
            )}
            {sent.skipped > 0 && (
              <p className="mt-1 text-[13px] text-soil-dark/70">{tn('offAlreadyHad', sent.skipped)}</p>
            )}
            {sent.untranslated.length > 0 && (
              <p className="mt-1 text-[13px] text-[#9a6210]">{t('offNoteAsWritten', { langs: langNames(sent.untranslated) })}</p>
            )}
          </div>
        ) : preview ? (
          <div className="mt-4 rounded-2xl bg-[#fdf5e6] p-4 ring-1 ring-[#d29a3a]/25">
            <p className="text-sm font-medium">
              {tn('offReaches', preview.farms, { districts: preview.districts.join(', ') })}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {Object.entries(preview.by_district).map(([d, n]) => <Pill key={d}>{d} · {n}</Pill>)}
            </div>

            <div className="mt-3 flex flex-wrap gap-1.5">
              {APP_LANGS.map(({ code, label }) => (
                <button key={code} onClick={() => setLang(code)} lang={code} title={code}
                  className={`rounded-full px-3 py-1 text-[13px] ring-1 ${lang === code ? 'bg-[#1d4a2c] text-white ring-[#1d4a2c]' : 'bg-white text-soil-dark/80 ring-soil-dark/15'}`}>
                  {label}
                </button>
              ))}
            </div>

            {/* What the chosen level does, before it is sent: high is the one that
                texts and emails every farm. The server says the same in English
                (preview.level_effects); this is it in the officer's language. */}
            <p className={`mt-3 text-[13px] ${level === 'high' ? 'font-semibold text-ember' : 'text-soil-dark/75'}`}>
              {t(level === 'high' ? 'offRiskHigh' : level === 'medium' ? 'offRiskMedium' : 'offRiskLow')}: {t(`offLevelEffect_${level}`)}
            </p>

            <div className="mt-2 rounded-xl bg-white p-3">
              {/* Each farm reads its own district; this is the sentence the
                  biggest district in the send will read. */}
              {preview.sample_district && Object.keys(preview.by_district).length > 1 && (
                <p className="mb-1.5 text-[12px] text-soil-dark/65">{t('offEachOwnDistrict', { district: preview.sample_district })}</p>
              )}
              <p lang={lang} className="text-sm">{preview.reason[lang]}</p>
              <ul lang={lang} className="mt-2 space-y-1 text-[13px] text-soil-dark/75">
                {(preview.tasks[lang] ?? []).map((task) => <li key={task}>• {task}</li>)}
              </ul>
            </div>
            {(preview.note_untranslated?.length ?? 0) > 0 && (
              <p className="mt-2 text-[13px] text-[#9a6210]">{t('offNoteAsWritten', { langs: langNames(preview.note_untranslated!) })}</p>
            )}

            {preview.farms === 0 ? (
              <p className="mt-3 text-[13px] text-ember">{t('offNoFarmMatches')}</p>
            ) : preview.over_limit ? (
              // The server refuses a send this large; a live button that then
              // failed with 422 was the screen promising what it could not do.
              <p className="mt-3 rounded-xl bg-[#fdf0ed] p-3 text-[13px] text-[#9a2f17]">
                {t('offOverLimit', { n: preview.farms, max: preview.max_farms ?? '' })}
              </p>
            ) : me?.is_demo ? (
              /* The shared demo officer is every visitor at once, and what it
                 sent landed on the demo fields the next visitor reads. It sees
                 exactly what would go out and sends nothing; the server
                 refuses the send either way. */
              <div className="mt-3 rounded-xl bg-white p-3 ring-1 ring-soil-dark/10">
                <p className="text-[13px] text-soil-dark/80">{t('offDemoOfficerPreviewOnly')}</p>
                <Link to="/signup/expert"
                  className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[#1d4a2c] text-[15px] font-semibold text-white hover:bg-[#245a35]">
                  {t('offRegisterOfficer')}
                </Link>
              </div>
            ) : (
              <button onClick={send} disabled={busy}
                className="mt-3 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-full bg-[#b5381c] text-[15px] font-semibold text-white hover:brightness-110 disabled:opacity-60">
                {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                {tn('offSendTo', preview.farms)}
              </button>
            )}
          </div>
        ) : (
          <button onClick={look} disabled={busy || !target}
            className="mt-5 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-full bg-[#1d4a2c] text-[15px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50">
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
            {t('offSeeWhatSent')}
          </button>
        )}
      </Card>
      </div>

      <div className={SIDE}>
        <Card className="p-5 lg:p-6">
          <CardHead icon={History} title={t('offSentFromOffice')} sub={t('offSentFromOfficeSub')} />
          {history.error && !history.data ? <div className="mt-4"><OError error={history.error} onRetry={history.reload} /></div>
            : !history.data ? <div className="mt-4"><PanelBone rows={4} /></div>
            : history.data.length === 0 ? (
              <p className="mt-4 rounded-2xl bg-[#f8f6f0] p-4 text-[14px] text-soil-dark/75">{t('offNothingIssued')}</p>
            ) : (
              <ul className="mt-3 divide-y divide-soil-dark/[0.07]">
                {(allSent ? history.data : history.data.slice(0, 5)).map((h) => {
                  const checked = h.farms > 0 ? Math.min(1, h.inspected / h.farms) : 0
                  return (
                    <li key={h.id} className="flex gap-3 py-3.5" title={t('offIssuedBy', { name: h.issued_by })}>
                      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#eef3e6] text-[#2f6a39]">
                        <FileText className="h-5 w-5" aria-hidden />
                      </span>
                      <div className="min-w-0 flex-1">
                      {/* The name without its crop prefix, which the crop label
                          below already says: "rice brown planthopper ·
                          advis..." was cut off on every row. */}
                      <div className="flex items-start justify-between gap-3">
                        <p className="min-w-0 text-[15px] font-semibold leading-snug">
                          {h.name ?? targetName(h.target, h.crop)}
                        </p>
                        <Pill tone={h.kind === 'inspection' ? 'sky' : 'leaf'} className="shrink-0 !py-0.5">{t(h.kind === 'inspection' ? 'offKindInspectionShort' : 'offKindAdvisoryShort')}</Pill>
                      </div>
                      <p className="mt-0.5 text-[13px] text-soil-dark/70">
                        <span>{t(`crop_${h.crop}`)}</span>
                        {' · '}{h.districts.length > 0 ? h.districts.join(', ') : t('offAllMyDistricts')}
                        {' · '}{date(h.issued_at)}
                        {h.level === 'high' && <span className="text-ember"> · {t('offRiskHigh')}</span>}
                      </p>
                      {h.note && (
                        <p className="mt-1.5 line-clamp-2 rounded-xl bg-[#f8f6f0] px-2.5 py-1.5 text-[13px] leading-snug text-soil-dark/80">
                          {h.note}
                        </p>
                      )}
                      <div className="mt-2 flex items-center gap-2">
                        <div className="flex-1 h-1 rounded-full bg-soil-dark/[0.07]" aria-hidden>
                          <span className="block h-full rounded-full bg-leaf" style={{ width: `${checked * 100}%` }} />
                        </div>
                        <span className="shrink-0 text-[12px] tabular-nums text-soil-dark/70">
                          {h.inspected === 0
                            ? <>{tn('offFarmsN', h.farms)} · <span className="text-ember">{t('offNoneChecked')}</span></>
                            : <>{t('offCheckedOf', { n: h.inspected, total: h.farms })}{h.found > 0 && <span className="text-ember font-medium"> · {t('offNFoundIt', { n: h.found })}</span>}</>}
                        </span>
                      </div>
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
          {/* Five, so the list ends about where the form beside it does. All
              eight left a column of empty page under the form. */}
          {history.data && history.data.length > 5 && (
            <button type="button" onClick={() => setAllSent((v) => !v)}
              className="mt-2 text-[14px] font-semibold text-leaf-deep hover:underline underline-offset-2">
              {allSent ? t('offShowFewer') : t('offShowAll', { n: history.data.length })}
            </button>
          )}
        </Card>
      </div>
      </div>

      {/* Full width: seven columns of what is building, and the one table on
          this page that needs the room. In the side column it squeezed until
          its own headers ran together. */}
      <Panel q={outlook} rows={6}>{(rows) => <OutlookPanel rows={rows} onDraft={draftFrom} />}</Panel>
    </>
  )
}
