// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type {
  AdvisoryDraft,
  AdvisoryIssued,
  AdvisoryPreview,
  AdvisoryRow,
  AdvisoryTargetRow,
  AlertView,
  AuthOptions,
  CaseBrief,
  CaseBundle,
  CaseCounts,
  CaseListItem,
  CaseMessage,
  CaseQuery,
  ClarifyResult,
  Contact,
  ContactRow,
  CropInfo,
  DarpanAnswer,
  DiagnoseResult,
  EmailPref,
  Farm,
  FarmDevice,
  FarmDossier,
  FollowupOutcomes,
  FollowUpSaid,
  Gaps,
  Home,
  Hotspots,
  IndentRow,
  KccPanel,
  KrishiAnswer,
  KrishiChip,
  LabelVerdict,
  LabReferral,
  Lang,
  LiveSummary,
  Me,
  ModelCard,
  NoticeItem,
  OfficeAction,
  OfficerLoad,
  OfficerPerformance,
  OtpSent,
  OutlookRow,
  PendingOfficer,
  PesticideBaseline,
  PlaceAt,
  PlaceHit,
  PlantClinic,
  ProblemView,
  ReadyQuestion,
  Role,
  RosterOfficer,
  SamplePhoto,
  SatelliteView,
  SmsRecent,
  SprayHour,
  StatePlaces,
  Summary,
  SweepJob,
  TargetView,
  TodayList,
  TrapReading,
  Treated,
  Trends,
  WeatherView,
  Worklist,
  Workload,
} from './types'
import { coarse, type FoundPlace } from '../lib/geocode'
import { markStale } from '../lib/hooks'

/** Fired when a signed-in call comes back 401 (session expired or revoked). */
export const UNAUTHORIZED = 'ar:unauthorized'

export class ApiError extends Error {
  status: number
  /** The field the server blamed, when it named one (`email`, `phone`). Lets a
   *  multi-step form reopen the step that owns it instead of showing the
   *  complaint beside a field that is no longer on screen. */
  field?: string
  /** The server's own name for the refusal, where it gave one. `demo_read_only`
   *  is the shared demo fields saying they are everybody's. */
  code?: string
  /** The whole refusal when the server sent an object: the facts that go
   *  with a code (`far_from_district` carries how many km, and which district). */
  info?: Record<string, unknown>
  constructor(status: number, message: string, field?: string, code?: string, info?: Record<string, unknown>) {
    super(message)
    this.status = status
    this.field = field
    this.code = code
    this.info = info
  }
}

/** How long to wait before calling a request lost.
 *
 *  A socket that stalls never rejects, so without this a screen waits for ever:
 *  the skeleton stays, no error is raised, and nothing offers to try again. At
 *  the edge of a field with one bar that is the ordinary case, not the rare
 *  one. An upload carries a photograph over the same link, so it is given
 *  considerably longer than a read before it is given up on. */
const READ_TIMEOUT_MS = 15000
const UPLOAD_TIMEOUT_MS = 60000
/** For a send that is safe to wait on: an outbox photo carries its own
 *  reference, so a slow upload that does arrive is answered once, and giving
 *  up on it early only means uploading the whole photo again. Shorter than
 *  the outbox lease (lib/outbox.ts LEASE_MS). */
export const PATIENT_UPLOAD_TIMEOUT_MS = 180000

async function req<T>(path: string, init?: RequestInit, timeoutMs?: number): Promise<T> {
  let res: Response
  // Honour a caller's own signal as well as the timeout, where one is given.
  const timeout = timeoutMs ?? (init?.body instanceof FormData ? UPLOAD_TIMEOUT_MS : READ_TIMEOUT_MS)
  const clock = new AbortController()
  const bell = setTimeout(() => clock.abort(), timeout)
  const theirs = init?.signal
  const relay = () => clock.abort()
  theirs?.addEventListener('abort', relay)
  try {
    res = await fetch(path, { ...init, signal: clock.signal })
  } catch {
    // A timeout and a dead network are the same thing to the person holding
    // the phone: the app could not reach the server. One message, one retry.
    throw new ApiError(0, 'offline')
  } finally {
    clearTimeout(bell)
    theirs?.removeEventListener('abort', relay)
  }
  if (!res.ok) {
    let detail = res.statusText
    let field: string | undefined
    let code: string | undefined
    let info: Record<string, unknown> | undefined
    try {
      const body = await res.json()
      const d = body.detail
      if (d && typeof d === 'object' && !Array.isArray(d)) info = d as Record<string, unknown>
      // A detail is usually the sentence to show. Some are an object carrying
      // that sentence plus the field at fault; read the sentence out of it
      // rather than printing the JSON at the person.
      if (typeof d === 'string') detail = d
      else if (d && typeof d === 'object' && typeof d.code === 'string' && !d.message) {
        code = d.code
        detail = d.code
      } else if (d && typeof d === 'object' && typeof d.message === 'string') {
        detail = d.message
        if (typeof d.field === 'string') field = d.field
        if (typeof d.code === 'string') code = d.code
      } else if (d !== undefined) detail = JSON.stringify(d)
    } catch {
      /* non-JSON error body */
    }
    if (res.status === 401 && !path.startsWith('/api/auth/')) window.dispatchEvent(new Event(UNAUTHORIZED))
    throw new ApiError(res.status, detail, field, code, info)
  }
  // A write went through: whatever a screen is holding may no longer be what
  // the server would say, so no freshness window covers it any more.
  if ((init?.method ?? 'GET').toUpperCase() !== 'GET') markStale()
  // 204 has no body to parse; a delete answers with one.
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

/** A multipart body for the endpoints that take the farmer's evidence.
 *  Empty fields are left out rather than sent as "undefined". */
function form(fields: Record<string, string | undefined>, photo?: Blob | null): FormData {
  const fd = new FormData()
  for (const [k, v] of Object.entries(fields)) if (v) fd.append(k, v)
  if (photo) fd.append('image', photo, 'report.jpg')
  return fd
}

/** The queue's filters as a query string, leaving out the ones not set. */
function caseParams(query: CaseQuery): string {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== '' && v !== false) p.set(k, String(v))
  }
  return p.toString()
}

export const api = {
  saveProfile: (body: Record<string, unknown>) =>
    req<Me>('/api/auth/me/profile', { ...json(body), method: 'PATCH' }),
  me: () => req<Me>('/api/auth/me'),
  /** Send a code to an email the signed-in person wants on their account:
   *  the one given at an SMS sign-up (no `email`), or a new one. */
  addEmail: (email: string | null, lang: Lang) =>
    req<OtpSent>('/api/auth/me/email', json({ email, lang })),
  verifyEmail: (challenge_id: string, code: string, lang: Lang) =>
    req<Me>('/api/auth/me/email/verify', json({ challenge_id, code, lang })),
  /** Text a code to the number waiting on the account (one typed at a sign-up
   *  whose code went by email); it is the account's once the code comes back. */
  addPhone: (lang: Lang) => req<OtpSent>('/api/auth/me/phone', json({ lang })),
  verifyPhone: (challenge_id: string, code: string, lang: Lang) =>
    req<Me>('/api/auth/me/phone/verify', json({ challenge_id, code, lang })),
  places: () => req<{ states: StatePlaces[] }>('/api/geo/places'),
  /** The place at a point, rounded to a village before it leaves the phone.
   *  `found` is what BigDataCloud told this browser (lib/geocode.ts), for the
   *  server to match to the Government's names. */
  whereAmI: (lat: number, lon: number, found?: FoundPlace | null) => {
    const q = new URLSearchParams({ lat: String(coarse(lat)), lon: String(coarse(lon)) })
    for (const k of ['state', 'district', 'village'] as const) if (found?.[k]) q.set(k, found[k] as string)
    return req<PlaceAt>(`/api/geo/reverse?${q}`)
  },
  findPlace: (q: string) => req<{ results: PlaceHit[] }>(`/api/geo/search?q=${encodeURIComponent(q)}`),

  authOptions: (lang: Lang) => req<AuthOptions>(`/api/auth/options?lang=${lang}`),
  checkIdentifiers: (body: { email?: string; phone?: string; lang: Lang }) =>
    req<{ free: boolean; field: string | null; message: string | null }>('/api/auth/check', json(body)),
  requestOtp: (body: { role: Role; purpose: 'signup' | 'login'; email?: string; phone?: string;
    identifier?: string; lang: Lang; turnstile_token?: string | null; device?: string }) =>
    req<OtpSent>('/api/auth/otp', json(body)),
  login: (challengeId: string, code: string, role: Role, lang: Lang, device?: string) =>
    req<Me>('/api/auth/login', json({ challenge_id: challengeId, code, role, lang, device })),
  /** An officer's second way in: a browser they trusted after signing in with a code. */
  deviceCheck: (device: string, role?: Role) =>
    req<{ available: boolean; name?: string | null; email?: string | null; who?: string | null }>(
      '/api/auth/device/check', json({ device, role })),
  deviceLogin: (device: string, lang: Lang, role?: Role) => req<Me>('/api/auth/device/login', json({ device, lang, role })),
  myDevices: (device?: string) => req<{
    devices: { id: number; browser: string; first_seen: string; last_seen: string; trusted_until: string | null; this: boolean }[]
    recognised: boolean; can_trust: boolean; trust_days: number }>('/api/auth/devices', json({ device })),
  untrustDevice: (id: number) => req<{ untrusted: boolean }>(`/api/auth/devices/${id}/untrust`, { method: 'POST' }),
  deviceTrust: (device: string, lang: Lang) =>
    req<{ trusted: boolean; days: number }>('/api/auth/device/trust', json({ device, lang })),
  signupFarmer: (body: Record<string, unknown>) => req<Me>('/api/auth/signup/farmer', json(body)),
  signupExpert: (body: Record<string, unknown>) => req<Me>('/api/auth/signup/expert', json(body)),
  demoLogin: (role: Role) => req<Me>('/api/auth/demo', json({ role })),
  /** `pushEndpoint`: this browser's notifications, dropped with the session. */
  logout: (pushEndpoint?: string | null) =>
    req<{ signed_out: boolean }>('/api/auth/logout', json({ push_endpoint: pushEndpoint ?? null })),

  /** Everything this account holds, as a PDF in the farmer's own language.
   *  A browser download, not a fetch: the server renders it, names it and the
   *  phone saves it. */
  myDataUrl: '/api/auth/me/data',
  eraseAccount: (confirm: string) =>
    req<{ erased: boolean; farms: number; problems: number; photographs: number }>(
      '/api/auth/me/erase', json({ confirm })),

  krishiHello: (lang: Lang, screen: string) =>
    req<{ text: string; suggestions: KrishiChip[] }>(`/api/krishi/hello?lang=${lang}&screen=${screen}`),
  krishiAsk: (body: { text?: string; topic?: string; lang: Lang; screen: string; farm_id?: number | null;
    prev_text?: string | null; prev_topic?: string | null }) =>
    req<KrishiAnswer>('/api/krishi/ask', json(body)),

  health: () => req<{ status: string; model: { is_stub: boolean }; voice: { configured: boolean } }>('/health'),

  crops: (lang: Lang) => req<CropInfo[]>(`/api/kb/crops?lang=${lang}`),
  targets: (lang: Lang, crop?: string) =>
    req<TargetView[]>(`/api/kb/targets?lang=${lang}${crop ? `&crop=${crop}` : ''}`),

  samples: (crop: string, lang: Lang) => req<SamplePhoto[]>(`/api/samples?crop=${crop}&lang=${lang}`),
  // A sample checked on a shared demo field, and its Doubt Doctor answer:
  // the real model and gate, saved nowhere (the demo fields are read-only).
  example: (farmId: number, url: string, lang: Lang) =>
    req<DiagnoseResult>(`/api/farms/${farmId}/example?url=${encodeURIComponent(url)}&lang=${lang}`),
  exampleAnswer: (farmId: number, cueId: string, answer: 'yes' | 'no' | 'unknown', lang: Lang) =>
    req<ClarifyResult>(`/api/farms/${farmId}/example/answer?cue_id=${encodeURIComponent(cueId)}&answer=${answer}&lang=${lang}`),
  farms: (lang: Lang) => req<Farm[]>(`/api/farms?lang=${lang}`),
  createFarm: (body: Record<string, unknown>) => req<Farm>('/api/farms', json(body)),
  harvest: (farmId: number, body: { harvested_on?: string; note?: string }) =>
    req<Farm>(`/api/farms/${farmId}/harvest`, json(body)),
  sow: (farmId: number, body: { crop: string; sowing_date: string; date_basis?: 'sown' | 'transplanted'; variety?: string }) =>
    req<Farm>(`/api/farms/${farmId}/sow`, json(body)),
  stillStanding: (farmId: number) => req<Farm>(`/api/farms/${farmId}/standing`, { method: 'POST' }),
  deleteFarm: (farmId: number) => req<void>(`/api/farms/${farmId}`, { method: 'DELETE' }),
  setFarmLang: (farmId: number, lang: Lang) =>
    req<Farm>(`/api/farms/${farmId}`, { ...json({ lang }), method: 'PATCH' }),
  setFarmLocation: (farmId: number, lat: number, lon: number, confirmFar = false) =>
    req<Farm>(`/api/farms/${farmId}`, { ...json({ lat, lon, confirm_far: confirmFar }), method: 'PATCH' }),
  home: (farmId: number, lang: Lang, signal?: AbortSignal) =>
    req<Home>(`/api/farms/${farmId}/home?lang=${lang}`, signal ? { signal } : undefined),

  // `clientRef` names this one photograph. A photo sent from the offline queue
  // may reach the server and lose its answer on the way back; sent again with
  // the same reference, the server hands back that answer instead of opening a
  // second case for the same plant.
  // `patient`: the outbox, with nobody watching a spinner, waits longer for a
  // slow upload instead of starting it again from the first byte.
  diagnose: (farmId: number, image: Blob, lang: Lang, scenario?: string, clientRef?: string,
             opts: { patient?: boolean } = {}) => {
    const fd = new FormData()
    fd.append('image', image, 'photo.jpg')
    fd.append('lang', lang)
    if (scenario) fd.append('demo_scenario', scenario)
    if (clientRef) fd.append('client_ref', clientRef)
    return req<DiagnoseResult>(`/api/farms/${farmId}/diagnose`, { method: 'POST', body: fd },
      opts.patient && clientRef ? PATIENT_UPLOAD_TIMEOUT_MS : undefined)
  },
  clarify: (problemId: number, cueId: string, answer: 'yes' | 'no' | 'unknown', lang: Lang) =>
    req<ClarifyResult>(`/api/problems/${problemId}/clarify`, json({ cue_id: cueId, answer, lang })),
  escalate: (problemId: number, lang: Lang) =>
    req<{ case: CaseListItem; message: string }>(`/api/problems/${problemId}/escalate?lang=${lang}`, {
      method: 'POST',
    }),
  problem: (problemId: number, lang: Lang) => req<ProblemView>(`/api/problems/${problemId}?lang=${lang}`),
  problemResult: (problemId: number, lang: Lang) =>
    req<DiagnoseResult>(`/api/problems/${problemId}/result?lang=${lang}`),
  liveSummary: (farmId: number, scanId: number, lang: Lang) =>
    req<LiveSummary>(`/api/farms/${farmId}/live/${scanId}?lang=${lang}`),
  // Multipart, because "it got worse" carries the farmer's photograph and
  // their own words to the officer. Without them the case arrived empty.
  followup: (id: number, response: 'improved' | 'no_change' | 'got_worse', lang: Lang,
             evidence?: { photo?: Blob | null; note?: string }, treated?: Treated) =>
    req<{ case?: CaseListItem; message?: string }>(`/api/followups/${id}`,
      { method: 'POST', body: form({ response, lang, treated, note: evidence?.note }, evidence?.photo) }),
  /** An answer to the officer's question: a choice, words, a photo, or any of them together. */
  answerQuestion: (problemId: number, questionId: number, lang: Lang,
                   said: { answer?: string; text?: string; photo?: Blob | null }) =>
    req<unknown>(`/api/problems/${problemId}/questions/${questionId}`,
      { method: 'POST', body: form({ lang, answer: said.answer, text: said.text }, said.photo) }),
  /** This question is in front of the farmer, on whichever screen shows it. */
  questionSeen: (problemId: number, questionId: number) =>
    req<{ seen: boolean }>(`/api/problems/${problemId}/questions/${questionId}/seen`, { method: 'POST' }),
  /** The farmer has this problem open: what the officer wrote on it has been read. */
  problemSeen: (problemId: number) => req<{ seen: boolean }>(`/api/problems/${problemId}/seen`, { method: 'POST' }),

  alerts: (farmId: number, lang: Lang) => req<AlertView[]>(`/api/farms/${farmId}/alerts?lang=${lang}`),
  alertOutcome: (id: number, outcome: 'nothing_found' | 'found' | 'snoozed', lang: Lang,
                 evidence?: { photo?: Blob | null; note?: string }) =>
    req<{ case?: CaseListItem; message?: string; problem_id?: number }>(
      `/api/alerts/${id}/outcome`,
      { method: 'POST', body: form({ outcome, lang, note: evidence?.note }, evidence?.photo) },
    ),
  runRisk: (farmId: number) => req<{ issued: number[] }>(`/api/farms/${farmId}/risk/run`, { method: 'POST' }),

  traps: (farmId: number) => req<TrapReading[]>(`/api/farms/${farmId}/traps`),
  addTrap: (farmId: number, body: Record<string, unknown>) =>
    req<{ issued: number[]; fired: { target: string; trigger: string; level: string }[] }>(
      `/api/farms/${farmId}/traps`,
      json(body),
    ),

  /** `target`: the problem the farmer picked, or 'none' for the crop alone;
   *  left out, the server uses the field's latest diagnosis. */
  labelCheck: (farmId: number, product: string, lang: Lang, target?: string) =>
    req<LabelVerdict>('/api/labelcheck', json({ farm_id: farmId, product, lang, target })),
  labelNote: (farmId: number, product: string, lang: Lang, target?: string) =>
    req<{ suggestion: string | null }>('/api/labelcheck/note', json({ farm_id: farmId, product, lang, target })),

  cases: (query: CaseQuery = {}) => req<CaseListItem[]>(`/api/cases?${caseParams(query)}`),
  bulkAssign: (caseIds: number[], toUserId: number | null) =>
    req<{ moved: number; skipped: number }>('/api/cases/bulk/assign', json({ case_ids: caseIds, to_user_id: toUserId })),
  devices: (farmId: number) => req<FarmDevice[]>(`/api/farms/${farmId}/devices`),
  /** The answer carries the token once; it is never served again. */
  addDevice: (farmId: number, label: string, kind: FarmDevice['kind']) =>
    req<FarmDevice>(`/api/farms/${farmId}/devices`, json({ label, kind })),
  revokeDevice: (farmId: number, deviceId: number) =>
    req<FarmDevice>(`/api/farms/${farmId}/devices/${deviceId}/revoke`, { method: 'POST' }),
  farmDossier: (id: number, lang: Lang = 'en') => req<FarmDossier>(`/api/officials/farms/${id}?lang=${lang}`),
  caseBundle: (id: number, lang: Lang = 'en') => req<CaseBundle>(`/api/cases/${id}?lang=${lang}`),
  caseCounts: () => req<CaseCounts>('/api/cases/counts'),
  readyQuestions: (lang: Lang = 'en') => req<ReadyQuestion[]>(`/api/cases/questions?lang=${lang}`),
  askFarmer: (id: number, question: string, lang: Lang, text?: string, textLang?: Lang | null) =>
    req<CaseMessage[]>(`/api/cases/${id}/ask?lang=${lang}`, json({ question, text: text ?? null, lang: textLang ?? null })),
  withdrawQuestion: (id: number, questionId: number, lang: Lang) =>
    req<CaseMessage[]>(`/api/cases/${id}/ask/${questionId}/withdraw?lang=${lang}`, { method: 'POST' }),
  closeBetter: (id: number) => req<unknown>(`/api/cases/${id}/close-better`, { method: 'POST' }),
  askColleague: (id: number, note: string | null, lang: Lang) =>
    req<unknown>(`/api/cases/${id}/opinion?lang=${lang}`, json({ note })),
  giveOpinion: (id: number, opinionId: number, label: string, note: string | null, lang: Lang) =>
    req<unknown>(`/api/cases/${id}/opinion/${opinionId}?lang=${lang}`, json({ label, note })),
  addContact: (farmId: number, body: { kind: 'call' | 'visit'; outcome: 'reached' | 'no_answer'; note?: string | null; case_id?: number | null }) =>
    req<ContactRow[]>(`/api/officials/farms/${farmId}/contacts`, json(body)),
  recordFollowup: (id: number, body: { response: FollowUpSaid; treated: Treated | null; note: string | null }) =>
    req<{ id: number; case_id: number | null }>(`/api/officials/followups/${id}/answer`, json(body)),
  todayList: (lang: Lang = 'en') => req<TodayList>(`/api/officials/today?lang=${lang}`),
  takeCase: (id: number) => req<CaseBrief>(`/api/cases/${id}/take`, { method: 'POST' }),
  /** `lab_id` names the clinic when the amendment sends a sample that had not gone. */
  amendCase: (id: number, body: { final_label: string; notes?: string | null; notes_lang?: Lang | null;
    referred_to_lab?: boolean; lab_id?: string | null; reason: string }) =>
    req<{ verdict: string; final_label: string; withdrawn_alerts: number; spread_alerts: number }>(
      `/api/cases/${id}/amend`, json(body)),
  officers: (district?: string) =>
    req<OfficerLoad[]>(`/api/cases/officers/list${district ? `?district=${encodeURIComponent(district)}` : ''}`),
  reassignCase: (id: number, toUserId: number | null) =>
    req<CaseBrief>(`/api/cases/${id}/reassign`, json({ to_user_id: toUserId })),
  workload: () => req<Workload>('/api/officials/workload'),
  worklist: (lang: Lang = 'en') => req<Worklist>(`/api/officials/worklist?lang=${lang}`),
  darpanHello: () => req<{ greeting: string; suggestions: { label: string; text: string }[] }>('/api/darpan/hello'),
  darpanAsk: (text: string) => req<DarpanAnswer>('/api/darpan/ask', json({ text })),
  officeActions: () => req<OfficeAction[]>('/api/officials/actions'),
  trends: () => req<Trends>('/api/officials/trends'),
  followupOutcomes: (lang: Lang) => req<FollowupOutcomes>(`/api/officials/followups?lang=${lang}`),
  smsRecent: () => req<SmsRecent>('/api/officials/sms'),
  performance: () => req<OfficerPerformance[]>('/api/officials/performance'),
  newCasesSince: (caseId: number, q: CaseQuery = {}) =>
    req<{ new_cases: number }>(`/api/cases/since/${caseId}?${caseParams(q)}`),
  snoozeCase: (id: number, hours = 24) => req<CaseBrief>(`/api/cases/${id}/snooze`, json({ hours })),
  wakeCase: (id: number) => req<CaseBrief>(`/api/cases/${id}/wake`, { method: 'POST' }),
  recordInspection: (alertId: number, outcome: 'found' | 'nothing_found') =>
    req<{ id: number; outcome: string }>(`/api/officials/alerts/${alertId}/outcome`, json({ outcome })),
  advisoryTargets: (crop: string, lang: Lang = 'en') =>
    req<AdvisoryTargetRow[]>(`/api/officials/advisories/targets?crop=${crop}&lang=${lang}`),
  advisoryPreview: (d: AdvisoryDraft) => req<AdvisoryPreview>('/api/officials/advisories/preview', json(d)),
  issueAdvisory: (d: AdvisoryDraft) => req<AdvisoryIssued>('/api/officials/advisories', json(d)),
  advisoryHistory: (lang: Lang = 'en') => req<AdvisoryRow[]>(`/api/officials/advisories?lang=${lang}`),
  pendingOfficers: () => req<PendingOfficer[]>('/api/officials/officers/pending'),
  roster: (district?: string) =>
    req<RosterOfficer[]>(`/api/officials/officers/roster${district ? `?district=${encodeURIComponent(district)}` : ''}`),
  /** `supervisor` left out keeps the rank as it is. */
  verifyOfficer: (userId: number, verified: boolean, supervisor?: boolean) =>
    req<{ user_id: number; verified: boolean }>(`/api/officials/officers/${userId}/verify`,
      json(supervisor === undefined ? { verified } : { verified, supervisor })),
  /** A supervisor puts a verified officer onto a district they cover themselves. */
  grantDistricts: (email: string, districts: string[]) =>
    req<{ user_id: number; name: string; districts: string[]; added: string[] }>('/api/officials/officers/districts',
      json({ email, districts })),
  /** End an officer's work in one district this supervisor covers. */
  removeDistrict: (userId: number, district: string) =>
    req<{ user_id: number; name: string; districts: string[]; removed: string; verified: boolean; released: number }>(
      `/api/officials/officers/${userId}/districts/remove`, json({ district })),
  declineOfficer: (userId: number, reason?: string) =>
    req<{ user_id: number; declined: boolean }>(`/api/officials/officers/${userId}/decline`,
      json({ reason: reason || null })),
  gaps: () => req<Gaps>('/api/officials/gaps'),
  indent: (lang: Lang = 'en') => req<IndentRow[]>(`/api/officials/indent?lang=${lang}`),
  routeCases: () => req<{ considered: number; assigned: number }>('/api/officials/cases/route', { method: 'POST' }),
  /** Re-read the open model cases with the deployed model. Closes nothing. */
  rereadCases: () => req<{ reread: number; skipped: number; left: number; actions: Record<string, number> }>('/api/officials/cases/reread', { method: 'POST' }),
  resolveCase: (id: number, body: Record<string, unknown>) =>
    req<{ verdict: string; final_label: string; model_label: string | null; spread_alerts: number; radius_km: number;
      lab_referral: LabReferral | null }>(
      `/api/cases/${id}/resolve`,
      json(body),
    ),
  labDirectory: (district?: string, crop?: string, lang: Lang = 'en') => {
    const p = new URLSearchParams({ lang })
    if (district) p.set('district', district)
    if (crop) p.set('crop', crop)
    return req<PlantClinic[]>(`/api/cases/labs/directory?${p.toString()}`)
  },
  /** No result is coming: the case goes back in the queue to be answered. */
  withdrawReferral: (caseId: number, note: string | null) =>
    req<CaseBrief>(`/api/cases/${caseId}/referral/withdraw`, json({ note })),
  /** What the plant clinic found. Amends the verdict when they disagree. */
  recordLabResult: (caseId: number, resultLabel: string, notes: string | null, notesLang: Lang | null = null) =>
    req<LabReferral & { label_changed: boolean; spread_alerts: number;
      /** The farmer had said it got worse, so an officer's answer is still owed. */
      case_open: boolean }>(
      `/api/cases/${caseId}/referral/result`,
      json({ result_label: resultLabel, notes, notes_lang: notesLang }),
    ),

  summary: (lang: Lang = 'en') => req<Summary>(`/api/officials/summary?lang=${lang}`),
  hotspots: (q: { days?: number; crop?: string; target?: string; lang?: Lang } = {}) => {
    const p = new URLSearchParams()
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== '') p.set(k, String(v))
    return req<Hotspots>(`/api/officials/hotspots?${p.toString()}`)
  },
  modelCard: () => req<ModelCard>('/api/officials/model'),
  outlook: (lang: Lang = 'en') => req<OutlookRow[]>(`/api/officials/outlook?lang=${lang}`),
  pesticideBaseline: () => req<PesticideBaseline>('/api/officials/pesticides'),
  kcc: () => req<KccPanel>('/api/officials/kcc'),
  sensor: (farmId: number) =>
    req<{ on: string; rain_mm: number | null; t_min: number | null; t_max: number | null; rh_max: number | null }[]>(`/api/farms/${farmId}/sensor`),
  addSensor: (farmId: number, readings: Record<string, unknown>[]) =>
    req<{ stored: number }>(`/api/farms/${farmId}/sensor`, json(readings)),
  /** Starts the district sweep and answers at once; read its progress with sweepProgress. */
  runAll: () => req<SweepJob>('/api/officials/risk/run-all', { method: 'POST' }),
  sweepProgress: (id: string) => req<SweepJob>(`/api/officials/risk/run-all/${id}`),

  weather: (farmId: number, lang: Lang) => req<WeatherView>(`/api/farms/${farmId}/weather?lang=${lang}`),
  satellite: (farmId: number) => req<SatelliteView>(`/api/farms/${farmId}/satellite`),
  notices: (farmId: number, lang: Lang) =>
    req<{ unread: number; items: NoticeItem[] }>(`/api/farms/${farmId}/notices?lang=${lang}`),
  markRead: (farmId: number, ids?: number[]) =>
    req<{ marked: number }>(`/api/farms/${farmId}/notices/read`, json({ ids: ids ?? null })),
  logSpray: (farmId: number, product: string | null, lang: Lang) =>
    req<{ id: number; sprayed_at: string; check: SprayHour | null }>(
      `/api/farms/${farmId}/sprays?lang=${lang}`,
      json({ product }),
    ),
  logWatering: (farmId: number, undo = false) =>
    req<{ watered_on: string | null }>(`/api/farms/${farmId}/watered`, json({ undo })),
  pushKey: () => req<{ public_key: string }>('/api/push/key'),
  pushSubscribe: (farmId: number, sub: PushSubscriptionJSON) =>
    req<{ subscribed: boolean }>(`/api/farms/${farmId}/push/subscribe`, json(sub)),
  pushStatus: (farmId: number, endpoint: string) =>
    req<{ on: boolean }>(`/api/farms/${farmId}/push/status`, json({ endpoint })),
  pushUnsubscribe: (endpoint: string) => req<{ subscribed: boolean }>('/api/push/unsubscribe', json({ endpoint })),
  pushTest: (farmId: number, lang: Lang) =>
    req<{ sent: number; removed: number; failed: number }>(`/api/farms/${farmId}/push/test?lang=${lang}`, { method: 'POST' }),
  // An officer's browser: told when a case lands on their desk.
  officerPushSubscribe: (sub: PushSubscriptionJSON) =>
    req<{ subscribed: boolean }>('/api/cases/push/subscribe', json(sub)),
  officerPushStatus: (endpoint: string) => req<{ on: boolean }>('/api/cases/push/status', json({ endpoint })),
  // With the browser's keys: the server lets the browser a subscription was
  // made in turn it off, whoever holds it (a shared office computer).
  officerPushUnsubscribe: (sub: PushSubscriptionJSON) =>
    req<{ subscribed: boolean }>('/api/cases/push/unsubscribe', json({ endpoint: sub.endpoint, keys: sub.keys })),
  officerPushTest: () =>
    req<{ sent: number; removed: number; failed: number }>('/api/cases/push/test', { method: 'POST' }),
  contact: (farmId: number) => req<Contact>(`/api/farms/${farmId}/contact`),
  saveContact: (farmId: number, email: string | null, email_pref: EmailPref) =>
    req<Contact>(`/api/farms/${farmId}/contact`, { ...json({ email, email_pref }), method: 'PUT' }),
  emailTest: (farmId: number) => req<{ status: string }>(`/api/farms/${farmId}/email/test`, { method: 'POST' }),
  emailSummary: (farmId: number) => req<{ status: string }>(`/api/farms/${farmId}/email/summary`, { method: 'POST' }),

  tts: async (text: string, lang: Lang, signal?: AbortSignal): Promise<Blob> => {
    const res = await fetch('/api/voice/tts', { ...json({ text, lang }), signal })
    if (!res.ok) throw new ApiError(res.status, 'tts failed')
    return res.blob()
  },
  stt: (audio: Blob, lang: Lang) => {
    const fd = new FormData()
    fd.append('audio', audio, 'speech.webm')
    fd.append('lang', lang)
    return req<{ transcript: string }>('/api/voice/stt', { method: 'POST', body: fd })
  },
}
