// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { cloneElement, isValidElement, useEffect, useId, useRef, useState, type InputHTMLAttributes, type ReactNode } from 'react'
import { Check, ChevronDown, Loader2, MailCheck, MessageSquare, Plus, Search, X } from 'lucide-react'
import type { OtpSent } from '../api/types'
import { ErrorBox, ListenButton } from '../ui/kit'
import { useFarmer } from '../farmer/FarmerContext'
import type { TKey } from '../lib/i18n'
import { deviceId } from './device'
import { wentBySms } from './helpers'
import { usePublishProgress } from './progress'

/** The form sits on a white card on every screen, so a white box would
 *  vanish into it: the boxes take the page's soft cream, which is how every
 *  other card in the app holds a field, and turn white while you type. */
const input =
  'w-full min-h-[48px] rounded-xl border px-3 bg-[#fbf8f1] text-[16px] transition-colors ' +
  'focus:outline-none focus:ring-2 focus:ring-leaf/30 focus:bg-white'

/** A form's own section. The card around every sign-in screen is drawn by
 *  the layout, so this is only the grouping. */
export function FormCard({ children }: { children: ReactNode }) {
  return <section>{children}</section>
}

/** The row the form ends on: a rule, then where you can go from here. */
export function Actions({ children }: { children: ReactNode }) {
  return <div className="mt-7 flex gap-3 border-t border-soil-dark/10 pt-6">{children}</div>
}

/** What a Field hands the box inside it: its name, its state, its note. */
export type FieldAria = { 'aria-labelledby': string; 'aria-invalid'?: boolean; 'aria-describedby'?: string }

/** A labelled input. `group` for a set of chips: a <label> would pass a tap
 *  on its title to the first chip inside it. A box wrapped in other markup
 *  (the phone number's +91) takes `children` as a function of the aria props. */
export function Field({ label, hint, error, optional, group = false, say, children }: {
  label: string; hint?: string; error?: string | false; optional?: boolean; group?: boolean
  /** An i18n key read aloud by the speaker button beside the label. Typed, so
   *  a key that does not exist is caught here and not as a silent missing clip. */
  say?: TKey
  children: ReactNode | ((aria: FieldAria) => ReactNode)
}) {
  const { t, lang } = useFarmer()
  const Tag = group ? 'div' : 'label'
  const noteId = useId()
  const labelId = useId()
  // The box is named by the label's words alone: a <label> would also lend it
  // the "Listen" button and the error under it. It says it is wrong and points
  // at the sentence saying why, so a screen reader that lands on it hears both
  // (no role=alert: a failed Next would shout every field at once).
  const aria: FieldAria = {
    'aria-labelledby': labelId,
    'aria-invalid': error ? true : undefined,
    'aria-describedby': error || hint ? noteId : undefined,
  }
  const field = typeof children === 'function'
    ? children(aria)
    : !group && isValidElement<Record<string, unknown>>(children)
      && (children.type === Input || children.type === Select || children.type === 'input')
      ? cloneElement(children, aria)
      : children
  return (
    // data-invalid lets a form find the first wrong field and move focus there.
    <Tag className="block" data-invalid={error ? '' : undefined}
      {...(group ? { role: 'group', 'aria-labelledby': labelId, 'aria-describedby': aria['aria-describedby'] } : {})}>
      {/* The speaker button is 36 px tall and a bare label is half that. On a
          phone each field stands alone and it does not matter; in a two-column
          row on a laptop it would leave the boxes beside each other out of
          line, so from `lg` up every label row is the taller of the two. */}
      <span className="flex items-center gap-2 text-[13px] font-medium text-soil-dark/80 mb-1 lg:min-h-[36px]">
        <span id={labelId} className="flex-1">
          {label}
          {optional && <span className="font-normal text-soil-dark/65"> · {t('authOptional')}</span>}
        </span>
        {/* The span swallows the mousedown: this sits inside a <label>, and a
            tap that reaches it would focus the field and raise the keyboard
            over the very help the farmer just asked to hear. */}
        {say && (
          <span onMouseDown={(e) => e.preventDefault()}>
            <ListenButton src={`/help/${lang}/${say}.mp3`} text={t(say)} lang={lang}
              label={t('listen')} stopLabel={t('stop')} compact />
          </span>
        )}
      </span>
      {field}
      {error ? (
        <span id={noteId} className="block mt-1 text-[13px] text-ember">{error}</span>
      ) : hint ? (
        <span id={noteId} className="block mt-1 text-[13px] text-soil-dark/70 leading-snug">{hint}</span>
      ) : null}
    </Tag>
  )
}

export function Input({ invalid, className = '', ...rest }: InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean }) {
  return <input {...rest} className={`${input} ${invalid ? 'border-ember/60' : 'border-soil-dark/20 focus:border-leaf'} ${className}`} />
}

export function Select({ value, onChange, children, invalid, ...aria }: {
  value: string; onChange: (v: string) => void; children: ReactNode; invalid?: boolean
  'aria-invalid'?: boolean; 'aria-describedby'?: string; 'aria-labelledby'?: string
}) {
  // The browser's own arrow and box differ from one engine to the next (Safari
  // drew a thin grey slab beside these inputs), so the box is drawn here.
  return (
    <div className="relative">
      <select value={value} onChange={(e) => onChange(e.target.value)} {...aria}
        className={`${input} appearance-none pr-10 ${value === '' ? 'text-soil-dark/70' : 'text-soil-dark'} ${
          invalid ? 'border-ember/60' : 'border-soil-dark/20 focus:border-leaf'}`}>
        {children}
      </select>
      <ChevronDown aria-hidden className="pointer-events-none absolute right-3 top-1/2 h-5 w-5 -translate-y-1/2 text-soil-dark/70" />
    </div>
  )
}

/** Several choices from a list too long to lay out as chips: a box that says
 *  what is picked, opening onto a list of tick boxes. Closes on a tap outside
 *  or Escape. */
export function MultiSelect<T extends string>({ options, value, onChange, placeholder, invalid, ...aria }: {
  options: { id: T; label: string }[]
  value: T[]
  onChange: (v: T[]) => void
  placeholder: string
  invalid?: boolean
  'aria-labelledby'?: string; 'aria-describedby'?: string; 'aria-invalid'?: boolean
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const listId = useId()
  const pickedId = useId()
  // pointerdown: one listener for a finger and a mouse. Escape hands focus
  // back to the box it came from.
  useEffect(() => {
    if (!open) return
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      setOpen(false)
      trigger.current?.focus()
    }
    document.addEventListener('pointerdown', away)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', esc) }
  }, [open])
  const toggle = (id: T) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id])
  const picked = options.filter((o) => value.includes(o.id))
  return (
    <div ref={box} className="relative">
      {/* Named by its label and by what is picked, which the label alone would hide. */}
      <button ref={trigger} type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-controls={listId} {...aria}
        aria-labelledby={aria['aria-labelledby'] ? `${aria['aria-labelledby']} ${pickedId}` : undefined}
        className={`${input} flex items-center gap-2 py-2 text-left ${open ? 'bg-white ring-2 ring-leaf/30' : ''} ${
          invalid ? 'border-ember/60' : 'border-soil-dark/20'}`}>
        <span id={pickedId} className="flex min-w-0 flex-1 flex-wrap gap-1.5">
          {picked.length === 0 && <span className="text-soil-dark/70">{placeholder}</span>}
          {picked.map((o) => (
            <span key={o.id} className="inline-flex items-center rounded-lg bg-leaf/10 px-2 py-0.5 text-[14px] font-medium text-leaf-deep">
              {o.label}
            </span>
          ))}
        </span>
        <ChevronDown aria-hidden className={`h-5 w-5 shrink-0 text-soil-dark/70 motion-safe:transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <ul id={listId}
          className="absolute z-30 mt-1.5 max-h-72 w-full overflow-y-auto rounded-xl border border-soil-dark/15 bg-white p-1.5 shadow-[0_18px_40px_-16px_rgba(43,29,18,0.35)]">
          {options.map((o) => {
            const on = value.includes(o.id)
            return (
              <li key={o.id}>
                <button type="button" onClick={() => toggle(o.id)} aria-pressed={on}
                  className={`flex min-h-[44px] w-full items-center gap-3 rounded-lg px-3 text-left text-[15px] ${
                    on ? 'bg-leaf/10 font-medium text-leaf-deep' : 'hover:bg-[#fbf8f1]'}`}>
                  <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-md border ${
                    on ? 'border-leaf-deep bg-leaf-deep text-white' : 'border-soil-dark/30 bg-white'}`}>
                    {on && <Check className="h-3.5 w-3.5" aria-hidden />}
                  </span>
                  {o.label}
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

/** Picking many from a long list, with both halves in sight: everything
 *  that can be picked on one side (searchable), what is picked on the other.
 *  Side by side once there is room, one above the other on a phone. */
export function DualList({ all, value, onChange, labels, invalid }: {
  all: string[]
  value: string[]
  onChange: (v: string[]) => void
  labels: { from: string; picked: string; search: string; addAll: string; clear: string; noMatch: string; none: string }
  invalid?: boolean
}) {
  const { t } = useFarmer()
  const [query, setQuery] = useState('')
  const q = query.trim().toLowerCase()
  const left = all.filter((d) => !value.includes(d) && d.toLowerCase().includes(q))
  const picked = [...value].sort((a, b) => a.localeCompare(b))
  const head = 'flex items-center justify-between gap-2 border-b border-soil-dark/10 px-3 py-2 text-[13px] font-semibold text-soil-dark/80'
  const small = '-my-1 min-h-[44px] rounded-lg px-2.5 text-[13px] font-medium text-leaf-deep hover:bg-leaf/10 disabled:text-soil-dark/45 disabled:hover:bg-transparent'
  return (
    <div className={`grid overflow-hidden rounded-2xl border bg-white sm:grid-cols-2 ${invalid ? 'border-ember/60' : 'border-soil-dark/15'}`}>
      <div className="flex min-h-0 flex-col border-b border-soil-dark/10 sm:border-b-0 sm:border-r">
        <div className={head}>
          <span>{labels.from} · {all.length}</span>
          <button type="button" className={small} disabled={left.length === 0}
            onClick={() => onChange([...new Set([...value, ...left])])}>{labels.addAll}</button>
        </div>
        <label className="relative block px-2 pt-2">
          <Search aria-hidden className="pointer-events-none absolute left-5 top-1/2 mt-1 h-4 w-4 -translate-y-1/2 text-soil-dark/60" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={labels.search} aria-label={labels.search}
            className="h-11 w-full rounded-lg bg-[#fbf8f1] pl-9 pr-3 text-[16px] focus:bg-white focus:outline-none focus:ring-2 focus:ring-leaf/30" />
        </label>
        <ul className="h-56 overflow-y-auto p-1.5 lg:h-64">
          {left.map((d) => (
            <li key={d}>
              <button type="button" onClick={() => onChange([...value, d])}
                className="group flex min-h-[44px] w-full items-center gap-2 rounded-lg px-2.5 text-left text-[15px] hover:bg-leaf/10">
                <Plus aria-hidden className="h-4 w-4 shrink-0 text-leaf-deep/60 group-hover:text-leaf-deep" />
                <span className="min-w-0 flex-1 truncate">{d}</span>
              </button>
            </li>
          ))}
          {left.length === 0 && <li className="px-2.5 py-3 text-[13px] text-soil-dark/75">{q ? labels.noMatch : '—'}</li>}
        </ul>
      </div>
      <div className="flex min-h-0 flex-col bg-[#f6f9f2]">
        <div className={head}>
          <span>{labels.picked} · {value.length}</span>
          <button type="button" className={small} disabled={value.length === 0} onClick={() => onChange([])}>{labels.clear}</button>
        </div>
        <ul className="max-h-56 overflow-y-auto p-1.5 sm:h-56 sm:max-h-none lg:h-[18.5rem]">
          {picked.map((d) => (
            <li key={d}>
              <button type="button" onClick={() => onChange(value.filter((x) => x !== d))} aria-label={`${t('authRemoveField')}: ${d}`}
                className="group flex min-h-[44px] w-full items-center gap-2 rounded-lg px-2.5 text-left text-[15px] font-medium text-leaf-deep hover:bg-white">
                <Check aria-hidden className="h-4 w-4 shrink-0" />
                <span className="min-w-0 flex-1 truncate">{d}</span>
                <X aria-hidden className="h-4 w-4 shrink-0 text-soil-dark/60 group-hover:text-ember" />
              </button>
            </li>
          ))}
          {picked.length === 0 && <li className="px-2.5 py-3 text-[13px] text-soil-dark/75">{labels.none}</li>}
        </ul>
      </div>
    </div>
  )
}

/** Tap-to-choose options: one (`multi` off) or several. `wide` is how many fit
 *  across once there is a laptop's room — seven irrigation sources stacked two
 *  at a time is a column of chips nobody needs to scroll past. */
export function Chips<T extends string>({ options, value, onChange, multi = false, columns, wide }: {
  options: { id: T; label: ReactNode }[]
  value: T[]
  onChange: (v: T[]) => void
  multi?: boolean
  columns?: 2 | 3
  wide?: 2 | 3 | 4
}) {
  const atLg = wide === 4 ? 'lg:grid-cols-4' : wide === 3 ? 'lg:grid-cols-3' : wide === 2 ? 'lg:grid-cols-2' : ''
  const toggle = (id: T) => {
    if (!multi) return onChange([id])
    onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id])
  }
  return (
    <div className={columns
      ? `grid gap-2 ${columns === 2 ? 'grid-cols-2' : 'grid-cols-2 sm:grid-cols-3'} ${atLg}`
      : 'flex flex-wrap gap-2'}>
      {options.map((o) => {
        const on = value.includes(o.id)
        return (
          <button type="button" key={o.id} onClick={() => toggle(o.id)} aria-pressed={on}
            className={`min-h-[44px] lg:min-h-[46px] rounded-xl border px-3 py-2 text-left text-[14px] font-medium flex items-center gap-2 transition-colors active:bg-leaf/5 ${
              on ? 'border-leaf-deep bg-leaf/10 text-leaf-deep'
                : 'border-soil-dark/15 bg-[#fbf8f1] hover:border-leaf/40 hover:bg-white'}`}>
            <span className="flex-1 min-w-0">{o.label}</span>
            {on && <Check className="w-4 h-4 shrink-0" />}
          </button>
        )
      })}
    </div>
  )
}

/** Where this sign-up has got to: the step, its name, and a bar of all of
 *  them. Published too, for the preview phone beside the card. */
export function Steps({ step, titles }: { step: number; titles: string[] }) {
  const { t } = useFarmer()
  usePublishProgress(step, titles)
  return (
    <div className="mb-6 rounded-2xl bg-[#f6f1e6] px-4 py-3.5">
      <p className="text-[13px] uppercase tracking-wider text-[#9a6210] font-semibold">
        {t('authStep').replace('{n}', String(step + 1)).replace('{total}', String(titles.length))}
      </p>
      <h2 className="mt-0.5 font-display text-[22px] leading-tight tracking-[-0.01em] text-[#1f3a26]">{titles[step]}</h2>
      <div className="mt-3 grid gap-1.5" style={{ gridTemplateColumns: `repeat(${titles.length}, 1fr)` }}>
        {titles.map((x, i) => (
          <span key={x + i} title={x} className={`h-1.5 rounded-full transition-colors ${i <= step ? 'bg-[#1d4a2c]' : 'bg-soil-dark/10'}`} />
        ))}
      </div>
    </div>
  )
}

export function Primary({ children, busy, disabled, onClick, type = 'button' }: {
  children: ReactNode; busy?: boolean; disabled?: boolean; onClick?: () => void; type?: 'button' | 'submit'
}) {
  return (
    <button type={type} onClick={onClick} disabled={disabled || busy}
      className="w-full min-h-[52px] rounded-full bg-[#1d4a2c] text-cream text-[15px] font-semibold flex items-center justify-center gap-2 shadow-[0_12px_24px_-14px_rgba(29,74,44,0.8)] disabled:opacity-45 disabled:shadow-none hover:bg-[#245a35] transition">
      {busy && <Loader2 className="w-4 h-4 animate-spin" />}
      {children}
    </button>
  )
}

export function Secondary({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}
      className="min-h-[52px] px-5 rounded-full border border-soil-dark/15 text-[15px] font-medium text-soil-dark/70 hover:bg-[#f6f1e6]">
      {children}
    </button>
  )
}

/** Six boxes over one real input, so paste, SMS/email autofill and the
 *  numeric keypad all work. */
export function CodeBoxes({ value, onChange, digits = 6, onComplete, label }: {
  value: string; onChange: (v: string) => void; digits?: number; onComplete?: (v: string) => void
  /** What a screen reader calls the box, in the reader's language. */
  label: string
}) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => ref.current?.focus(), [])
  // Capped on a laptop: six boxes stretched across the full column read as six
  // letterboxes rather than six digits.
  return (
    <div className="relative" onClick={() => ref.current?.focus()}>
      <input ref={ref} value={value} inputMode="numeric" autoComplete="one-time-code" maxLength={digits}
        aria-label={label}
        onChange={(e) => {
          const v = e.target.value.replace(/\D/g, '').slice(0, digits)
          onChange(v)
          if (v.length === digits) onComplete?.(v)
        }}
        className="absolute inset-0 w-full h-full opacity-0 cursor-text" />
      <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${digits}, 1fr)` }} aria-hidden>
        {Array.from({ length: digits }, (_, i) => (
          <span key={i}
            className={`h-14 rounded-xl border-2 bg-[#fbf8f1] flex items-center justify-center text-2xl font-semibold tabular-nums ${
              i === value.length ? 'border-leaf-deep' : value[i] ? 'border-leaf/40' : 'border-soil-dark/15'}`}>
            {value[i] ?? ''}
          </span>
        ))}
      </div>
    </div>
  )
}

/** "Trust this device", under a form that ends in a code. The browser is read
 *  only once this is ticked (a farmer's never is otherwise), and one that
 *  cannot be recognised says so here, not by a one-tap that never appears. */
export function TrustDevice({ checked, onChange }: { checked: boolean; onChange: (on: boolean) => void }) {
  const { t } = useFarmer()
  const [unreadable, setUnreadable] = useState(false)
  const tick = (on: boolean) => {
    onChange(on)
    setUnreadable(false)
    if (on) {
      void deviceId().then((id) => {
        if (id) return
        setUnreadable(true)
        onChange(false)
      })
    }
  }
  return (
    <label className="flex min-h-[44px] cursor-pointer items-start gap-3 rounded-xl bg-[#fbf8f1] p-3 text-[14px] ring-1 ring-soil-dark/10">
      <input type="checkbox" checked={checked} onChange={(e) => tick(e.target.checked)}
        className="mt-0.5 h-5 w-5 shrink-0 accent-[#1d4a2c]" />
      <span>
        <span className="font-semibold text-soil-dark">{t('authTrustDevice')}</span>
        <span className="mt-0.5 block text-[13px] text-soil-dark/75" role={unreadable ? 'alert' : undefined}>
          {t(unreadable ? 'deviceUnreadable' : 'authTrustHint')}
        </span>
      </span>
    </label>
  )
}

/** Send a code, then take it. `request` asks the server to send a code — by
 *  SMS to a farmer's mobile number where the server can, else by email — and
 *  `verify` finishes the login or sign-up with it. Once sent, the panel says
 *  where the code really went, because a farmer's SMS that failed falls back
 *  to their email, and "check your messages" would send them to the wrong
 *  place. */
export function CodePanel({ sendLabel, request, verify, submitLabel, blocked, note }: {
  sendLabel: string
  request: () => Promise<OtpSent>
  verify: (challengeId: string, code: string) => Promise<void>
  submitLabel: string
  /** Something on this screen is still outstanding — the officer's undertaking.
   *  Sending a code first would spend the code and then refuse the sign-up. */
  blocked?: boolean
  /** The line under the send button: where the code is going to go. */
  note?: string
}) {
  const { t } = useFarmer()
  const [sent, setSent] = useState<OtpSent | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [wait, setWait] = useState(0)

  useEffect(() => {
    if (wait <= 0) return
    const id = window.setTimeout(() => setWait((w) => w - 1), 1000)
    return () => window.clearTimeout(id)
  }, [wait])

  const send = async () => {
    setBusy(true)
    setError(null)
    try {
      const s = await request()
      setSent(s)
      setCode('')
      setWait(s.resend_in)
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const submit = async (c = code) => {
    if (!sent || c.length !== sent.digits) return
    setBusy(true)
    setError(null)
    try {
      await verify(sent.challenge_id, c)
    } catch (e) {
      setError(e as Error)
      setCode('')
    } finally {
      setBusy(false)
    }
  }

  if (!sent) {
    return (
      <div className="space-y-3">
        {error && <ErrorBox offlineLabel={t('offline')} error={error} />}
        <Primary busy={busy} disabled={blocked} onClick={send}>{sendLabel}</Primary>
        <p className="text-[13px] text-soil-dark/70 text-center">{note ?? t('authEmailNote')}</p>
      </div>
    )
  }
  const sms = wentBySms(sent)
  const Icon = sms ? MessageSquare : MailCheck
  return (
    <div className="space-y-4">
      <div className="flex gap-3 items-start rounded-2xl bg-leaf/10 text-leaf-deep p-3" role="status">
        <Icon className="w-5 h-5 shrink-0 mt-0.5" aria-hidden />
        <div className="text-[13px] leading-snug">
          <p className="font-medium">{t(sms ? 'authCodeSentSms' : 'authCodeSent').replace('{to}', sent.sent_to)}</p>
          <p className="text-leaf-deep/80 mt-0.5">{t(sms ? 'authCodeSmsWait' : 'authCodeCheckSpam')}</p>
        </div>
      </div>
      <CodeBoxes value={code} onChange={setCode} digits={sent.digits} onComplete={(c) => void submit(c)} label={t('authEnterCode')} />
      {error && <ErrorBox offlineLabel={t('offline')} error={error} />}
      <Primary busy={busy} disabled={code.length !== sent.digits} onClick={() => void submit()}>{submitLabel}</Primary>
      <p className="text-center text-[13px]">
        {/* Not a live region: one that changes every second reads the count
            aloud every second. The sr-only one below speaks once, at zero. */}
        {wait > 0 ? (
          <span className="inline-flex min-h-[44px] items-center text-soil-dark/70">{t('authResendIn').replace('{s}', String(wait))}</span>
        ) : (
          // A full thumb's height: a code that never came is the moment this is needed.
          <button type="button" onClick={send} disabled={blocked || busy}
            className="inline-flex min-h-[44px] items-center px-2 text-[14px] text-leaf-deep font-medium underline underline-offset-2 disabled:opacity-50">
            {t('authResend')}
          </button>
        )}
        <span className="sr-only" aria-live="polite">{wait > 0 ? '' : t('authResend')}</span>
      </p>
    </div>
  )
}

