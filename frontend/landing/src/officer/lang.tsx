// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Lang } from '../api/types'
import { dateLocale, LANGS, loadLocale, makeT } from '../lib/i18n'
import { ErrorBox } from '../ui/kit'

/** The district office in the officer's own language.
 *
 *  The console was English only, while the officers it serves write their
 *  notes and ring their farmers in Marathi and Hindi. The strings live in the
 *  same tables as the farmer app's (lib/i18n.ts and locales/*.json, keys
 *  starting `off`), so one translation step serves both. The choice is kept on
 *  this device, apart from the farmer app's, since one browser is often both.
 */
export const OFFICER_LANG_KEY = 'ar.officer.lang'

type Vars = Record<string, string | number>
export type OT = (key: string, vars?: Vars) => string

interface Ctx {
  lang: Lang
  setLang: (l: Lang) => void
  /** A string in the officer's language, with `{name}` slots filled. */
  t: OT
  /** One of two keys by count: `${base}One` for 1, `${base}` otherwise, with {n}. */
  tn: (base: string, n: number, vars?: Vars) => string
  /** A date as this language writes it. */
  date: (iso: string | Date | null | undefined, opts?: Intl.DateTimeFormatOptions) => string
}

function saved(): Lang {
  try {
    const v = localStorage.getItem(OFFICER_LANG_KEY)
    return LANGS.find((l) => l.ready && l.code === v)?.code ?? 'en'
  } catch {
    return 'en'
  }
}

export const fill = (s: string, vars?: Vars) =>
  vars ? s.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m)) : s

function build(lang: Lang, setLang: (l: Lang) => void): Ctx {
  const raw = makeT(lang)
  const t: OT = (key, vars) => fill(raw(key), vars)
  return {
    lang, setLang, t,
    tn: (base, n, vars) => t(n === 1 ? `${base}One` : base, { n, ...vars }),
    date: (iso, opts = { day: 'numeric', month: 'short' }) => {
      if (!iso) return '—'
      const d = typeof iso === 'string' ? new Date(iso.length === 10 ? `${iso}T00:00:00` : iso) : iso
      return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleDateString(dateLocale(lang), opts)
    },
  }
}

const OfficerLang = createContext<Ctx>(build('en', () => {}))

export function OfficerLangProvider({ children }: { children: ReactNode }) {
  const [lang, setState] = useState<Lang>(saved)
  // The table arrives with the language; until it has, English stands in
  // rather than key names. The count goes into the context value, so every
  // screen redraws in the new language the moment its table lands.
  const [loaded, setLoaded] = useState(0)
  useEffect(() => {
    let live = true
    void loadLocale(lang).then((fresh) => { if (live && fresh) setLoaded((n) => n + 1) })
    return () => { live = false }
  }, [lang])
  const setLang = useCallback((l: Lang) => {
    setState(l)
    try { localStorage.setItem(OFFICER_LANG_KEY, l) } catch { /* private mode: this visit only */ }
  }, [])
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `loaded` is the point
  const value = useMemo(() => build(lang, setLang), [lang, setLang, loaded])
  return <OfficerLang.Provider value={value}>{children}</OfficerLang.Provider>
}

export const useOT = () => useContext(OfficerLang)

/** The language picker in the office's header: every language the app speaks,
 *  each in its own script. */
export function OfficerLangPicker() {
  const { lang, setLang, t } = useOT()
  return (
    <label className="relative flex items-center">
      <span className="sr-only">{t('offLanguage')}</span>
      <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}
        className="min-h-[40px] cursor-pointer appearance-none rounded-full bg-white/10 px-3.5 text-[14px] font-medium text-white outline-none ring-1 ring-white/20 transition hover:bg-white/15 focus-visible:ring-2 focus-visible:ring-white">
        {LANGS.filter((l) => l.ready).map((l) => (
          <option key={l.code} value={l.code} className="text-soil-dark">{l.label}</option>
        ))}
      </select>
    </label>
  )
}

/** The error box in the officer's language: its "Try again" and its
 *  no-connection sentence were English on every officer page. */
export function OError({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  const { t } = useOT()
  return <ErrorBox error={error} onRetry={onRetry} retryLabel={t('offTryAgain')} offlineLabel={t('offOffline')} />
}
