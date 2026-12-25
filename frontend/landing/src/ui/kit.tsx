// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useEffect, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'
import { AlertTriangle, Loader2, Mic, MicOff, Square, Volume2, VolumeX, WifiOff } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { Heatmap, Lang } from '../api/types'

/** One grey block where content will land. Screens assemble these into the
 *  shape of the real screen, so nothing jumps when the data arrives. Held still
 *  for anyone who asked their system for less motion. */
export function Bone({ className = '' }: { className?: string }) {
  return <span aria-hidden className={`block rounded-xl bg-soil-dark/10 motion-safe:animate-pulse ${className}`} />
}

/** A paragraph of bones; the last line is short, the way text ends. */
export function BoneLines({ lines = 3, className = '' }: { lines?: number; className?: string }) {
  return (
    <span aria-hidden className={`block space-y-2 ${className}`}>
      {Array.from({ length: lines }, (_, i) => (
        <Bone key={i} className={`h-3 rounded-full ${i === lines - 1 ? 'w-2/3' : 'w-full'}`} />
      ))}
    </span>
  )
}

/** Wraps a screen's bones: one polite announcement for a screen reader, which
 *  reads the label instead of the shapes. */
export function Loading({ label, className = '', children }: {
  label?: string; className?: string; children: ReactNode
}) {
  return (
    <div role="status" aria-busy="true" aria-live="polite" className={`animate-fadein ${className}`}>
      <span className="sr-only">{label ?? 'Loading'}</span>
      {children}
    </div>
  )
}

export function PageSkeleton({ label }: { label?: string }) {
  return (
    <Loading label={label}>
      <div className="min-h-screen bg-cream px-4 py-8">
        <div className="max-w-md mx-auto space-y-5 lg:max-w-3xl">
          <Bone className="h-8 w-1/2" />
          <Bone className="h-36 w-full rounded-2xl" />
          <Bone className="h-24 w-full rounded-2xl" />
          <BoneLines lines={3} />
        </div>
      </div>
    </Loading>
  )
}

export function ErrorBox({ error, onRetry, retryLabel = 'Retry', offlineLabel = 'Cannot reach the AnnRakshak server.', describe }: {
  error: Error; onRetry?: () => void; retryLabel?: string
  /** The no-signal sentence in the reader's language. It was English for
   *  every farmer, on the screen they most need to understand. */
  offlineLabel?: string
  /** The sentence to show for this error, where the reader should not see the
   *  server's own (English) words: the farmer app passes farmerMessage. */
  describe?: (e: Error) => string
}) {
  const offline = error.message === 'offline' || (error instanceof ApiError && error.status === 0)
  return (
    <div role="alert" className="rounded-2xl border border-ember/30 bg-ember/5 p-4 flex gap-3 items-start">
      {offline ? <WifiOff className="w-5 h-5 text-ember shrink-0" aria-hidden /> : <AlertTriangle className="w-5 h-5 text-ember shrink-0" aria-hidden />}
      <div className="flex-1 text-[15px]">
        <p className="text-soil-dark/85">{describe ? describe(error) : offline ? offlineLabel : error.message}</p>
        {onRetry && (
          <button onClick={onRetry}
            className="-ml-3 mt-1 inline-flex min-h-[44px] items-center px-3 font-semibold text-ember underline underline-offset-2">
            {retryLabel}
          </button>
        )}
      </div>
    </div>
  )
}

export function Pill({ children, tone = 'neutral', className = '' }: {
  children: ReactNode; tone?: 'neutral' | 'leaf' | 'ochre' | 'ember' | 'sky' | 'dark'; className?: string
}) {
  const tones = {
    neutral: 'bg-soil-dark/5 text-soil-dark/70',
    leaf: 'bg-leaf/15 text-leaf-deep',
    ochre: 'bg-ochre/15 text-[#8a5a17]',
    ember: 'bg-ember/10 text-ember',
    sky: 'bg-sky-100 text-sky-800',
    dark: 'bg-leaf-deep text-cream',
  }
  return (
    <span className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[13px] font-medium ${tones[tone]} ${className}`}>
      {children}
    </span>
  )
}

export function Card({ children, className = '', ...rest }: { children: ReactNode; className?: string } & Omit<HTMLAttributes<HTMLDivElement>, 'className' | 'children'>) {
  // Drop the default white when the caller names its own background. Two
  // background utilities on one element is a fight decided by their order in
  // the generated stylesheet, not by the order they are written here — and
  // bg-white happens to win it. A dark card asked for with `bg-soil-dark`
  // came out white, which on a card that also sets `text-cream` means a
  // panel of invisible text.
  // The white card both apps are built from: lifted off the page by a soft
  // shadow and a hairline ring rather than a drawn border.
  const shell = 'rounded-[22px] shadow-[0_10px_30px_-20px_rgba(43,29,18,0.4)] ring-1 ring-soil-dark/[0.07]'
  const base = /(^|\s)bg-/.test(className) ? shell : `${shell} bg-white`
  return <div {...rest} className={`${base} ${className}`}>{children}</div>
}

/** Reads text aloud with Sarvam Bulbul via the backend (key stays server-side).
 *
 *  `src` is a clip of this same text made ahead of time (public/help, built by
 *  backend/make_tour_audio.py). Where one exists it plays at the tap, with no
 *  request, no wait on a weak connection and no voice credit; if it is missing
 *  or will not play, the button falls back to reading `text` live, so the
 *  farmer still hears the same words either way. */
/** What a Listen button says when the audio will not play, and a Speak
 *  button when it heard nothing it could use. These used to fail as a tint
 *  that faded in two seconds — for a farmer who cannot read the screen, the
 *  button simply did nothing. */
const PLAY_FAILED: Record<string, string> = {
  en: 'Could not play', hi: 'चल नहीं पाया', mr: 'वाजवता आले नाही', bn: 'চালানো গেল না', ta: 'இயக்க முடியவில்லை',
  te: 'ప్లే కాలేదు', kn: 'ಪ್ಲೇ ಆಗಲಿಲ್ಲ', ml: 'പ്ലേ ചെയ്യാനായില്ല', gu: 'વગાડી શકાયું નહીં', pa: 'ਚੱਲ ਨਹੀਂ ਸਕਿਆ', od: 'ବଜାଇ ହେଲା ନାହିଁ',
}
const HEARD_NOTHING: Record<string, string> = {
  en: 'Could not hear you', hi: 'आवाज़ सुनाई नहीं दी', mr: 'आवाज ऐकू आला नाही', bn: 'শুনতে পাইনি', ta: 'கேட்க முடியவில்லை',
  te: 'వినిపించలేదు', kn: 'ಕೇಳಿಸಲಿಲ್ಲ', ml: 'കേൾക്കാനായില്ല', gu: 'સંભળાયું નહીં', pa: 'ਸੁਣਾਈ ਨਹੀਂ ਦਿੱਤਾ', od: 'ଶୁଣିହେଲା ନାହିଁ',
}

export function ListenButton({ text, lang, label, stopLabel, src, compact = false, tone = 'dark' }: {
  text: string; lang: Lang; label: string; stopLabel: string; src?: string
  compact?: boolean; tone?: 'dark' | 'light'
}) {
  const [state, setState] = useState<'idle' | 'loading' | 'playing' | 'error'>('idle')
  const audio = useRef<HTMLAudioElement | null>(null)
  const url = useRef<string | null>(null)
  // Whether this button is still on screen. A reading requested here can come
  // back after the farmer has moved on; played then, it is a voice speaking on
  // another screen with no button to stop it.
  const alive = useRef(true)
  const tts = useRef<AbortController | null>(null)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      tts.current?.abort()
      audio.current?.pause()
      audio.current = null
      if (url.current) URL.revokeObjectURL(url.current)
      url.current = null
    }
  }, [])

  /** Play `a` here, unless this button has gone in the meantime. */
  const play = async (a: HTMLAudioElement) => {
    if (!alive.current) return false
    audio.current = a
    a.onended = () => setState('idle')
    await a.play()
    if (!alive.current) {
      a.pause()
      return false
    }
    setState('playing')
    return true
  }

  const toggle = async () => {
    if (state === 'playing') {
      audio.current?.pause()
      setState('idle')
      return
    }
    setState('loading')
    try {
      if (src) {
        try {
          await play(new Audio(src))
          return
        } catch {
          // no clip for this language yet, or it will not decode: read it live
        }
      }
      tts.current?.abort()
      const asked = new AbortController()
      tts.current = asked
      const blob = await api.tts(text, lang, asked.signal)
      if (!alive.current) return
      if (url.current) URL.revokeObjectURL(url.current)
      url.current = URL.createObjectURL(blob)
      await play(new Audio(url.current))
    } catch {
      if (!alive.current) return
      setState('error')
      setTimeout(() => alive.current && setState('idle'), 4000)
    }
  }

  const failed = PLAY_FAILED[lang] ?? PLAY_FAILED.en
  return (
    <span className="relative inline-flex">
      <button
        onClick={toggle}
        aria-label={state === 'playing' ? stopLabel : state === 'error' ? failed : label}
        className={`inline-flex items-center justify-center gap-1.5 rounded-full font-medium transition-colors ${
          compact ? 'w-11 h-11 shrink-0' : 'min-h-[44px] px-4 text-[14px]'
        } ${state === 'playing' ? 'bg-ochre text-soil-dark' : state === 'error' ? 'bg-ember text-white' : tone === 'light' ? 'bg-cream text-leaf-deep' : 'bg-leaf-deep text-cream'}`}
      >
        {state === 'loading' ? <Loader2 className="w-5 h-5 animate-spin" aria-hidden />
          : state === 'playing' ? <Square className="w-4 h-4" aria-hidden />
          : state === 'error' ? <VolumeX className="w-5 h-5" aria-hidden />
          : <Volume2 className="w-5 h-5" aria-hidden />}
        {!compact && (state === 'playing' ? stopLabel : state === 'error' ? failed : label)}
      </button>
      {/* Said out loud by a screen reader, and shown beside a round button
          that has no room for words of its own. */}
      <span role="status" className={compact && state === 'error'
        ? 'absolute right-0 top-full z-10 mt-1 whitespace-nowrap rounded-full bg-ember px-2.5 py-1 text-[13px] font-medium text-white shadow'
        : 'sr-only'}>
        {state === 'error' ? failed : ''}
      </span>
    </span>
  )
}

/** Push-to-talk with Sarvam Saaras via the backend. */
export function VoiceButton({ lang, onText, label, recordingLabel, compact = false }: {
  lang: Lang; onText: (t: string) => void; label: string; recordingLabel: string; compact?: boolean
}) {
  const [state, setState] = useState<'idle' | 'recording' | 'busy' | 'error'>('idle')
  const rec = useRef<MediaRecorder | null>(null)
  // Leaving the screen mid-recording used to leave the microphone on until the
  // 15-second timer, then upload the clip and hand its words to a screen that
  // was gone. Now leaving stops the microphone and throws the clip away.
  const alive = useRef(true)
  const stream = useRef<MediaStream | null>(null)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      window.clearTimeout(timer.current)
      if (rec.current?.state === 'recording') rec.current.stop()   // onstop sees alive=false: no upload
      stream.current?.getTracks().forEach((t) => t.stop())
      stream.current = null
    }
  }, [])

  const start = async () => {
    try {
      const mic = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (!alive.current) {          // left while the permission prompt was up
        mic.getTracks().forEach((t) => t.stop())
        return
      }
      stream.current = mic
      const chunks: Blob[] = []
      const r = new MediaRecorder(mic)
      r.ondataavailable = (e) => chunks.push(e.data)
      r.onstop = async () => {
        window.clearTimeout(timer.current)
        mic.getTracks().forEach((t) => t.stop())
        stream.current = null
        if (!alive.current) return
        setState('busy')
        try {
          const { transcript } = await api.stt(new Blob(chunks, { type: r.mimeType }), lang)
          if (!alive.current) return
          onText(transcript.trim())
          setState('idle')
        } catch {
          if (!alive.current) return
          setState('error')
          setTimeout(() => alive.current && setState('idle'), 4000)
        }
      }
      rec.current = r
      r.start()
      setState('recording')
      timer.current = window.setTimeout(() => r.state === 'recording' && r.stop(), 15000)
    } catch {
      if (!alive.current) return
      setState('error')
      setTimeout(() => alive.current && setState('idle'), 4000)
    }
  }
  const failed = HEARD_NOTHING[lang] ?? HEARD_NOTHING.en

  return (
    <button
      type="button"
      onClick={() => (state === 'recording' ? rec.current?.stop() : state === 'idle' && start())}
      aria-label={state === 'recording' ? recordingLabel : state === 'error' ? failed : label}
      className={`relative inline-flex items-center justify-center gap-1.5 rounded-xl text-[15px] font-medium border transition-colors ${
        compact ? 'w-11 h-11 shrink-0' : 'min-h-[48px] px-4'} ${
        state === 'recording' ? 'bg-ember text-cream border-ember motion-safe:animate-pulse'
          : state === 'error' ? 'bg-ember/10 border-ember text-ember' : 'bg-white border-soil-dark/20 text-soil-dark'
      }`}
    >
      {state === 'busy' ? <Loader2 className="w-5 h-5 animate-spin" aria-hidden />
        : state === 'recording' ? <Square className="w-4 h-4" aria-hidden />
        : state === 'error' ? <MicOff className="w-5 h-5" aria-hidden />
        : <Mic className="w-5 h-5" aria-hidden />}
      {!compact && (state === 'recording' ? recordingLabel : state === 'error' ? failed : label)}
      <span role="status" className={compact && state === 'error'
        ? 'absolute bottom-full left-0 z-10 mb-1 whitespace-nowrap rounded-full bg-ember px-2.5 py-1 text-[13px] font-medium text-white shadow'
        : 'sr-only'}>
        {state === 'error' ? failed : ''}
      </span>
    </button>
  )
}

const FLOOR = 0.4
const GATE = 0.7

/** Confidence with the gate's own thresholds drawn on it, so the farmer can see
 *  why the app advised, asked or escalated. */
export function ConfidenceMeter({ value, label, askLabel = 'ask', adviseLabel = 'advise' }: {
  value: number; label: string; askLabel?: string; adviseLabel?: string
}) {
  const pct = Math.round(value * 100)
  const tone = value >= GATE ? 'bg-leaf' : value >= FLOOR ? 'bg-ochre' : 'bg-ember'
  return (
    <div>
      <div className="flex items-baseline justify-between text-[13px] mb-1">
        <span className="font-semibold text-soil-dark">{pct}% {label}</span>
      </div>
      <div role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={label}
        className="relative h-2.5 rounded-full bg-soil-dark/10 overflow-visible">
        <div className={`h-full rounded-full ${tone} transition-all duration-700`} style={{ width: `${pct}%` }} />
        {[FLOOR, GATE].map((m) => (
          <span key={m} className="absolute -top-1 w-0.5 bg-soil-dark/55" style={{ left: `${m * 100}%`, height: 18 }} />
        ))}
      </div>
      <div className="relative mt-0.5 h-5 text-[13px] text-soil-dark/70" aria-hidden>
        <span className="absolute -translate-x-1/2" style={{ left: `${FLOOR * 100}%` }}>{askLabel}</span>
        <span className="absolute -translate-x-1/2" style={{ left: `${GATE * 100}%` }}>{adviseLabel}</span>
      </div>
    </div>
  )
}

function jet(v: number): [number, number, number] {
  const r = Math.min(1, Math.max(0, 1.5 - Math.abs(4 * v - 3)))
  const g = Math.min(1, Math.max(0, 1.5 - Math.abs(4 * v - 2)))
  const b = Math.min(1, Math.max(0, 1.5 - Math.abs(4 * v - 1)))
  return [r * 255, g * 255, b * 255]
}

/** Real Grad-CAM from the model, drawn on a canvas over the photo. */
export function GradCamOverlay({ heatmap, opacity = 0.45 }: { heatmap: Heatmap; opacity?: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = ref.current
    if (!c) return
    const { grid, rows, cols } = heatmap
    c.width = cols
    c.height = rows
    const ctx = c.getContext('2d')!
    const img = ctx.createImageData(cols, rows)
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        const v = grid[y][x]
        const [r, g, b] = jet(v)
        const i = (y * cols + x) * 4
        img.data[i] = r
        img.data[i + 1] = g
        img.data[i + 2] = b
        img.data[i + 3] = Math.round(255 * Math.min(1, v * 1.2) * opacity)
      }
    }
    ctx.putImageData(img, 0, 0)
  }, [heatmap, opacity])
  return (
    <canvas
      ref={ref}
      aria-hidden
      className="absolute inset-0 w-full h-full pointer-events-none"
      style={{ imageRendering: 'auto', filter: 'blur(6px)' }}
    />
  )
}

export function SectionTitle({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="mb-3">
      <h2 className="font-instrument-serif text-2xl leading-tight text-soil-dark">{children}</h2>
      {sub && <p className="text-[13px] text-soil-dark/75 mt-0.5">{sub}</p>}
    </div>
  )
}
