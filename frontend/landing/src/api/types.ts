// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

export type Lang = 'en' | 'hi' | 'mr' | 'bn' | 'ta' | 'te' | 'kn' | 'ml' | 'gu' | 'pa'
export type GateOutcome = 'advise' | 'clarify' | 'escalate' | 'retake'

export interface Farm {
  id: number
  farmer_name: string
  crop: string
  crop_name: string
  photo_diagnosis: boolean
  variety: string | null
  /** How the field is watered, where the farmer said. */
  irrigation?: Irrigation | null
  state?: string | null
  district: string
  village: string | null
  lat: number
  lon: number
  location_source: 'gps' | 'district'
  area_acres: number
  sowing_date: string
  date_basis: 'sown' | 'transplanted'
  stage: string
  stage_name: string
  das: number
  lang: Lang
  is_demo: boolean
  /** A shared showcase field: shown to every demo visitor, changed by none of
   *  them. The app offers them a field of their own instead. */
  read_only?: boolean
  /** 'growing', 'dormant' or 'fallow'. The row is the field; the crop on it is
   *  a season. 'dormant' is past its season end with nobody having said what
   *  happened. */
  status?: 'growing' | 'dormant' | 'fallow'
  /** The day this field's season is taken to be over. */
  season_end_on?: string
  season_check_on?: string | null
  /** When the crop is expected off, and how much that prediction is worth.
   *  'observed' the satellite saw the canopy go; 'thermal' computed from this
   *  field's own temperatures; 'calendar' the crop's typical duration. */
  expected_harvest?: {
    on: string
    basis: 'observed' | 'thermal' | 'calendar'
    confidence: 'high' | 'medium' | 'low'
    gdd: number | null
    gdd_target: number | null
  }
  harvested_on?: string | null
  /** Past the last stage the crop calendar knows: time to close the season. */
  season_over?: boolean
  /** Seasons this field has already finished. */
  seasons?: number
  /** The worst alert standing against this field in the last week, if any.
   *  Sent with the list so the picker can say which field needs a person. */
  alert?: FarmAlert | null
}

export interface FarmAlert {
  level: 'high' | 'medium' | 'low'
  name: string
  issued_on: string
  answered: boolean
}

export interface TargetView {
  id: string
  crop: string
  kind: string
  tier: string
  name: string
  signature: string
  agent?: string | null
  confidence?: number
  trap_etl?: number | null
  /** This pest's trap rule: an action level per trap per night or per week,
   *  or 'arrival' (the first moths raise a watch). None: no published level.
   *  A nightly level alerts only after `nights` nights in a row at or above it. */
  trap?: { per: 'night' | 'week' | 'arrival'; etl: number | null; nights?: number } | null
}

export interface LadderRung {
  tier: 'cultural' | 'biological' | 'chemical'
  action?: string
  ingredient?: string
  product?: string
  class?: string
  dose?: string
  timing?: string
  verified?: boolean
  label_rule?: string
  /** WHO class II or worse: shown, with fuller protective clothing in label_rule. */
  hazard?: { who_class: 'Ia' | 'Ib' | 'II'; label: string }
  /** The registered waiting period before harvest, or where to read it, as a sentence. */
  waiting?: string
  for_field?: string
  quantity?: { amount: number; unit: string; water_l: number }
  /** A chemical rung: a spray, or a treatment of next season's seed. */
  use?: 'spray' | 'seed'
  /** A field step or natural control: where the advice comes from. */
  source?: string
  /** Set when ICAR, an agricultural university or the government IPM packages
   *  recommend this step. */
  backing?: 'recommended'
}

/** A registered bio-pesticide or neem product for this problem, offered
 *  before any chemical. Every one rests on a CIB&RC registration. */
export interface OrganicOption {
  ingredient: string
  product: string
  kind: 'bio-agent' | 'botanical' | 'pheromone'
  use: 'spray' | 'seed' | 'root_dip' | 'dispenser'
  dose: string
  timing?: string
  waiting?: string
  for_field?: string
  quantity?: { amount: number; unit: string; water_l: number | null }
  source?: string
  backing?: 'registered'
}

/** A preparation made at home. Either recommended by ICAR, an agricultural
 *  university or government IPM guidance, or from the ICAR natural farming
 *  protocol; never a registered product. */
export interface HomemadeOption {
  prep: string
  name: string
  dose: string
  timing: string
  recipe: string[]
  source: string
  recipe_source?: string | null
  backing: 'recommended' | 'natural_farming'
  /** The amount for the farmer's own field, where the source gives one per acre. */
  for_field?: string | null
}

export interface Citation {
  title: string
  publisher: string
  url?: string
}

export interface IcarInstitute {
  id: string
  name: string
  city: string
  state: string
  phone?: string
  email?: string
  email_note?: string
}

/** An entry from the ICAR technology repository, linked to our targets. */
export interface IcarTech {
  id: string
  type: 'biocontrol' | 'variety' | 'practice' | 'monitoring' | 'app' | 'reference'
  audience: 'farmer' | 'official'
  short: string
  source_name: string
  summary: string
  claim: string | null
  supply: string | null
  link_reason: string | null
  lead_time_days: number | null
  crops: string[]
  targets: string[]
  institute: IcarInstitute
  for_target?: string | null
}

export interface Advisory {
  target: string
  name: string
  signature: string
  what_to_check: string
  what_to_avoid: string[]
  ladder: LadderRung[]
  /** Registered organic products; empty when none is registered for this problem. */
  organic?: OrganicOption[]
  homemade?: HomemadeOption[]
  /** pest, disease, virus — or deficiency/disorder, which no pesticide treats. */
  kind?: string
  /** Set when no pesticide is registered for this pest or disease on this crop. */
  chemical_none?: string | null
  expert_trigger: string
  citations: Citation[]
  icar_options: IcarTech[]
  /** Some pesticide, dose or what-not-to-spray line is the English: no native
   *  speaker has approved its translation into this language yet. */
  in_english?: boolean
}

export interface CaseBrief {
  id: number
  status: string
  reason: string
  queue_position: number
  /** The officer this case was routed to; null when no officer covers the district yet. */
  assigned_to: number | null
  assigned_name: string | null
  /** When this desk has to have answered by (office hours, IST). Past it the
   *  case moves to the next eligible officer on its own. It is also what the
   *  farmer is told, in place of a made-up number of minutes. */
  respond_by: string | null
  /** How many desks have already let that clock run out. */
  handovers: number
  response_hours?: number
}

/** The district office's own work: what needs a person today. */
export interface Worklist {
  overdue_cases: { id: number; district: string; hours: number }[]
  overdue_count: number
  /** Past the mark but set aside on purpose (waiting on a lab, a better
   *  photo): counted apart, as the queue's overdue view leaves them out. */
  overdue_snoozed: number
  /** Open cases on this viewer's queue (their desk and the unplaced; every
   *  case for a supervisor), not counting those set aside. */
  open_count: number
  unrouted: number[]
  pending_officers: number
  building: { target: string; name: string; crop: string; farms: number }[]
  unnamed_problems: number
  sla_hours: number
}

export interface AdvisoryDraft {
  target: string
  crop: string
  districts: string[]
  kind: 'advisory' | 'inspection'
  level: 'low' | 'medium' | 'high'
  note?: string | null
  /** Everyone of this crop, only those already alerted, only those near a
   *  confirmed case, or only those at a susceptible stage. */
  audience?: 'all' | 'alerted' | 'nearby' | 'stage'
  /** The language the note is written in; only needed to tell Hindi from Marathi. */
  note_lang?: Lang | null
}

/** A problem an officer may issue an advisory for: everything the knowledge
 *  base can hand a farmer tasks for, not only what the risk engine has raised
 *  this week. `alerted` is how many farms it has already flagged. */
export interface AdvisoryTargetRow {
  target: string
  name: string
  crop: string
  kind: string
  alerted: number
}

export interface AdvisoryPreview {
  target: string
  name: string
  crop: string
  kind: string
  audience?: string
  districts: string[]
  farms: number
  over_limit: boolean
  max_farms?: number
  /** Each farm reads its own district; this is the one the preview shows. */
  sample_district?: string
  note_lang?: Lang | null
  /** Languages the note could not be translated into just now: those readers get it as written. */
  note_untranslated?: Lang[]
  reason: Record<string, string>
  tasks: Record<string, string[]>
  by_district: Record<string, number>
  /** What each level does (texted, emailed, held at night), said before sending. */
  level_effects?: Record<'low' | 'medium' | 'high', string>
}

export interface AdvisoryIssued {
  id: number | null
  note_untranslated?: Lang[]
  sent: number
  skipped: number
  /** Farms that already heard from the office twice today and were not sent a third. */
  capped?: number
  /** Sent at night: phones and texts wait for 6 am; an open app has it now. */
  held_until_morning?: boolean
  districts: string[]
  target: string
  kind: string
}

export interface AdvisoryRow {
  id: number
  issued_by: string
  issued_at: string | null
  target: string
  /** The problem's name in the reader's language. */
  name?: string | null
  crop: string
  districts: string[]
  kind: string
  level: string
  note: string | null
  farms: number
  /** What came back: an advisory nobody answers is worth seeing. */
  inspected: number
  found: number
  still_waiting: number
}

export interface PendingOfficer {
  user_id: number
  name: string
  email: string | null
  phone: string | null
  designation: string
  organisation: string
  employee_id: string
  qualification: string
  qualification_other?: string | null
  salutation?: string | null
  salutation_name?: string | null
  speciality_other?: string | null
  experience_years: number
  districts: string[]
  crops: string[]
  /** What verification actually rests on: where they work, and who to ring. */
  department: string | null
  office: string | null
  office_phone: string | null
  joined_service_on: string | null
  posted_since: string | null
  reporting: { name: string; designation: string; contact: string } | null
  declared_at: string | null
}

/** Officers already let in, for the supervisor who answers for them. */
export interface RosterOfficer {
  user_id: number
  name: string
  email: string | null
  phone: string | null
  designation: string
  organisation: string
  districts: string[]
  crops: string[]
  specialities: string[]
  supervisor: boolean
  is_me: boolean
  /** Whether this viewer may take the badge back or change the rank: every
   *  district of the officer's is one the viewer covers, and not themselves. */
  may_change: boolean
  /** Of several districts, the ones the viewer covers and may take them off. */
  may_remove: string[]
}

/** A problem an officer named that the model cannot: the training backlog. */
export interface Gaps {
  total: number
  /** The ones on fields this officer may open, in the officers' own words. */
  rows: GapRow[]
  /** The rest of the state's, as counts only. */
  elsewhere: { district: string; crop: string; cases: number }[]
  /** Farmers' photos with an expert's label the next training run can learn
   *  from; null in the demo office, whose verdicts are never trained on. */
  for_training: number | null
}

export interface GapRow {
  id: number
  case_id: number
  on: string | null
  district: string
  crop: string
  model_label: string | null
  expert: string
  note: string | null
  referred_to_lab: boolean
}

/** One input to stock. A count only where the catalogue states a dose per
 *  hectare; otherwise the area, for the officer to read against the label. */
export interface IndentLine {
  input: string
  institute?: string | null
  pack: string | null
  amount: number | null
  hectares: number
  quantity: string
  /** 'order_now': the institute's notice applies — order today and it arrives
   *  about arrives_by. 'order_now_if_above': only above lead_time_above units. */
  order: 'order_now' | 'order_now_if_above' | null
  arrives_by: string | null
  lead_time_days: number | null
  lead_time_above: number | null
  supply: Record<string, string> | string | null
}

export interface IndentRow {
  target: string
  name: string
  crop: string
  farms: number
  acres: number
  hectares: number
  districts: string[]
  /** Farms at high risk (each farm once). */
  high: number
  inputs: { id: string; short: string; institute?: string | null }[]
  suggested: IndentLine[]
  /** Next sowing's stock: resistant varieties and seed treatments. */
  next_season: { input: string; institute: string | null; kind: 'variety' | 'seed_treatment' }[]
  /** The advice ladder's biological step, when no ICAR product is catalogued
   *  for this problem. Not always a thing to buy — brown planthopper's is
   *  "protect the spiders already in the field" — so the screen labels it. */
  biological: string | null
  /** ICAR microbial pesticides not ordered: the register does not carry them
   *  for this crop and problem, so the farmer's spray check would refuse them. */
  withheld?: { input: string; why: string }[]
}

/** Darpan's answer: lines built from the district's own rows, and the screens
 *  those numbers came from. */
export interface DarpanAnswer {
  intent: string
  asked: string
  lines: string[]
  go: { label: string; to: string }[]
}

export interface Trends {
  from: string
  cases: TrendSeries
  alerts: TrendSeries
  verdicts: TrendSeries
}

export interface TrendSeries {
  series: number[]
  this_week: number
  last_week: number
  change_pct: number | null
}

export interface OfficerPerformance {
  user_id: number
  name: string
  resolved: number
  median_hours: number | null
  agreed: number
  corrected: number
  agreement: number | null
}

export interface OfficeAction {
  id: number
  actor: string
  action: string
  subject: string | null
  subject_id: number | null
  detail: Record<string, unknown>
  at: string | null
}

export interface CaseQuery {
  status?: 'open' | 'pending_lab' | 'resolved' | 'all'
  scope?: 'mine' | 'all' | 'unassigned'
  district?: string
  crop?: string
  target?: string
  severity?: string
  overdue?: boolean
  snoozed?: boolean
  q_text?: string
  sort?: 'oldest' | 'newest'
  /** The language the model's guesses are named in. */
  lang?: Lang
}

/** The number to ring, or why this officer is not shown it: the case is
 *  waiting to be taken, or it is on somebody else's desk. */
export interface FarmerContact {
  phone?: string | null
  phone_held?: 'take_case' | 'not_yours' | null
}

export interface FarmDossier {
  farm: Farm & FarmerContact
  contacts?: ContactRow[]
  sprays?: Spray[]
  followups_due?: { id: number; problem_id: number; due_on: string; name: string | null }[]
  /** Whether this officer may give the field a trap or probe key now. */
  may_add_device: boolean
  open_problems: number
  problems: { id: number; target: string | null; name: string | null; status: string; severity: string; opened: string | null }[]
  cases: { id: number; status: string; reason: string; target: string | null; name: string | null;
    assigned_to: number | null; created: string | null }[]
  alerts: { id: number; target: string; name: string; level: string; trigger: string; issued_on: string; outcome: string | null }[]
  inspection_rate: number | null
  found_rate: number | null
  confirmations: { case_id: number; final_label: string; final_name: string | null; verdict: string;
    expert: string; on: string | null; amended: boolean; notes: string | null }[]
}

export interface OfficerLoad {
  user_id: number
  name: string
  designation: string
  districts: string[]
  open_cases: number
  resolved_cases: number
  oldest_wait_hours: number | null
}

export interface Workload {
  officers: OfficerLoad[]
  unassigned: number
  open_total: number
  /** Open cases the model opened that the deployed model has not read yet;
   *  null on the labelled stub, which re-reads nothing. */
  older_reads?: number | null
}

/** This field's greenness from clear Sentinel-2 / Landsat 8 scenes. */
export interface CaseSatellite {
  latest: { on: string; mean: number; source: string }
  previous: { on: string; mean: number; source: string } | null
  change: number | null
  band: string | null
  drop: boolean
  age_days: number
  quiet_stage: boolean
  series: { on: string; mean: number; source?: string }[]
}

export interface Heatmap {
  grid: number[][]
  rows: number
  cols: number
  method: string
  class: string
  /** On a photo the model found unfamiliar: the part to photograph up close,
   *  as [x0, y0, x1, y1] fractions of the square frame. */
  closer_region?: number[]
}

export interface Gate {
  outcome: GateOutcome
  reason: string
  confidence: number
  threshold: number
  alternatives: TargetView[]
}

/** A held-out test photo checked on a shared demo field and saved nowhere
 *  (GET /api/farms/{id}/example). The demo fields are read-only, so this is how
 *  a visitor sees an answer at all. */
export interface ExampleInfo {
  url: string
  /** The dataset the photo came from, by its own name (ICAR, MH-SoyaHealthVision…). */
  source_name: string
  /** What the photo's dataset label says it shows, in the farmer's language. */
  true_name: string
}

/** A Doubt Doctor answer, kept as the code it was sent as and named in the
 *  farmer's language only when shown, so it follows a language switch. */
export interface DoubtAnswer {
  cue_id: string
  question: string
  answer: 'yes' | 'no' | 'unknown'
}

export interface DiagnoseResult {
  /** null for an example: nothing was saved, so there is nothing to act on. */
  problem_id: number | null
  diagnosis_id?: number
  image_url: string | null
  is_stub: boolean
  model_version: string
  heatmap?: Heatmap | null
  prior_bias?: Record<string, number>
  gate: Gate
  message: string
  advisory?: Advisory
  healthy_note?: string
  clarify?: { cue_id: string; question: string; candidates: TargetView[] }
  case?: CaseBrief
  followup?: { id: number; due_on: string }
  /** Set client-side when the farmer answered the Doubt Doctor. On advice it
   *  says what settled the diagnosis; on an example, which is saved nowhere,
   *  it is the only record of the answer, so a language switch can ask again. */
  answered?: DoubtAnswer
  example?: ExampleInfo
}

export interface ClarifyResult {
  problem_id: number | null
  outcome: 'advise' | 'escalate'
  message?: string
  resolved_target?: string
  advisory?: Advisory
  followup?: { id: number; due_on: string }
  case?: CaseBrief
}

export interface AlertView {
  id: number
  farm_id: number
  target: string
  name: string
  crop: string
  tier: string
  trigger: string
  level: 'low' | 'medium' | 'high'
  reason: string
  tasks: string[]
  issued_on: string
  outcome: string | null
  can_photo: boolean
}

export interface WeatherDay {
  on: string
  rh_max: number | null
  t_min: number | null
  t_max: number | null
  rain_mm: number | null
  forecast: boolean
  from_sensor: boolean
}

export interface RainContext {
  subdivision: string
  month: string
  normal_month_mm: number
  expected_to_date_mm?: number
  observed_mm: number | null
  departure_pct?: number
  days?: number
  source?: string
  text?: string
}

export interface FarmDevice {
  id: number
  farm_id: number
  label: string
  /** What this credential may write — a permission, not a description. */
  kind: 'trap' | 'sensor' | 'both'
  token_prefix: string
  created_at: string | null
  last_seen_at: string | null
  /** Never posted, or not for two days: the server decides, so both screens agree. */
  quiet: boolean
  readings: number
  revoked: boolean
  /** Who added it, when an account did. An officer often hangs the trap. */
  added_by?: string | null
  by_officer?: boolean
  yours?: boolean
  /** The farmer stops any device; an officer only one they added. */
  may_stop: boolean
  /** Present exactly once: in the answer to the request that made the device. */
  token?: string
}

export interface PlantClinic {
  id: string
  kind: 'kvk' | 'sau' | 'icar'
  name: string
  district: string
  address: string | null
  phone: string | null
  email: string | null
  /** The page the entry was read from. Shown to the officer, not the farmer. */
  source: string
  /** The university behind a Krishi Vigyan Kendra — the number to ring when the
   *  centre itself publishes none. */
  university: { name: string; phone: string | null; email: string | null; address: string | null } | null
  in_district: boolean
}

export interface LabReferral {
  id: number
  status: 'pending' | 'result_recorded' | 'cancelled'
  lab: PlantClinic | null
  referred_by: string
  referred_at: string | null
  /** What the farmer has to cut, pack and carry. Empty once a result is in. */
  sampling_steps: string[]
  result_label: string | null
  result_name: string | null
  result_notes: string | null
  result_notes_translated: boolean
  result_by: string | null
  result_at: string | null
}

export interface ProblemView {
  id: number
  farm_id: number
  status: string
  severity: string
  opened_at: string | null
  target: string | null
  name: string | null
  image_url: string | null
  gate_outcome: GateOutcome | null
  gate_reason: string | null
  closer_region?: number[] | null
  confidence: number | null
  is_stub: boolean | null
  advisory_source: string | null
  advisory: Advisory | null
  case: CaseBrief | null
  expert: {
    verdict: string
    final_label: string
    /** Whose finding it is: the officer, or the laboratory that overruled them. */
    expert_name: string
    /** A laboratory result changed the label; the officer's note is withheld. */
    by_laboratory: boolean
    notes: string | null
    referred_to_lab: boolean
  } | null
  lab_referral: LabReferral | null
  followup: { id: number; due_on: string; due: boolean } | null
  questions?: FarmerQuestion[]
}

export interface Home {
  farm: Farm
  weather: { source: string; fetched_at?: string; days: WeatherDay[] }
  rain_context: RainContext | null
  alerts: AlertView[]
  problems: ProblemView[]
  followups_due: { id: number; problem_id: number; due_on: string; name: string | null }[]
  /** What the officer has asked and not been told yet. */
  questions?: FarmerQuestion[]
  model: { is_stub: boolean; model_version: string }
}

export interface LabelVerdict {
  code: string
  message: string
  ingredient: string | null
  product: string | null
  is_veto: boolean
  /** 'stop' = known to be wrong here, 'unknown' = no record of it, 'caution' =
   *  registered, but the card warns against its family here, 'ok' = no objection found. */
  tone: 'stop' | 'unknown' | 'caution' | 'ok'
  /** A preparation made at home (neem oil, NSKE), not a registered product. */
  homemade?: string | null
  /** The heading, from the server: machine-translated only once reviewed. */
  title?: string
  /** No record of this input: the app may fetch an AI note from
   *  /api/labelcheck/note, which never waits the verdict above. */
  note_available?: boolean
  /** The warning is the English: no native speaker has checked it in this language yet. */
  in_english?: boolean
  target: string | null
}

export interface TrapReading {
  id: number
  device_id: number | null
  target: string
  trap_type: string
  count: number
  traps: number
  nights: number
  recorded_on: string
  per_trap_night: number
}

export interface CaseListItem extends CaseBrief, Partial<CaseMarks> {
  /** Closed on the farmer's word that the crop is better, with no diagnosis. */
  closed_better?: boolean
  created_at: string | null
  farm_id: number
  farmer_name: string
  district: string
  crop: string
  severity: string
  photo: string | null
  model_top: TargetView | null
  is_stub: boolean | null
  /** When it was answered, and with what. Set only on resolved cases. */
  resolved_at?: string | null
  verdict?: { verdict: 'confirmed' | 'corrected'; final_label: string; name: string | null; by: string; referred_to_lab: boolean } | null
}

export interface LiveReading {
  outcome: 'advise' | 'clarify' | 'escalate' | 'retake'
  reason: string
  target: string | null
  /** The target's name in the officer's language, when it is a known target. */
  name: string | null
  confidence: number
  model_version: string
  from_model: string
  /** How many of the problem's photographs it read. Its answer stands for
   *  them all: one still needing a person keeps the case with a person. */
  photos?: number
  at: string
}

/** A case's verdict as an officer reads it back. */
export interface CaseVerdict {
  verdict: 'confirmed' | 'corrected'
  final_label: string
  model_label: string | null
  final_name: string | null
  expert_name: string
  notes: string | null
  referred_to_lab: boolean
  on: string | null
  amended_at: string | null
  reasons?: VerdictReason[] | null
  /** When the farmer first opened it; null: not yet. */
  seen_at?: string | null
}

/** The numbers the console's badges carry, counted over the viewer's own queue. */
export interface CaseCounts {
  open: number
  overdue: number
  overdue_snoozed: number
  unassigned: number
  snoozed: number
  audits: number
  mine: number
  sla_hours: number
}

/** A district risk sweep running behind the console. */
export interface SweepJob {
  id: string
  status: 'running' | 'done' | 'failed'
  farms: number
  done: number
  failed: number
  alerts_issued: number
  weather_sources: Record<string, number>
  error: string | null
  started_at: string
  finished_at: string | null
}

export type Treated = 'yes' | 'partly' | 'no'
export type FollowUpSaid = 'improved' | 'no_change' | 'got_worse'
export interface Spray { product: string | null; on: string }

/** What a queue row and a case say about the farmer (talk.row_marks). */
export interface CaseMarks {
  news: FollowUpSaid | 'replied' | null
  news_at: string | null
  news_unread: boolean
  waiting_on_farmer: number
}

/** One question to the farmer and what came back (talk.for_officer). */
export interface CaseMessage {
  id: number
  key: string
  kind: 'photo' | 'choice' | 'words'
  question: string
  asked_by: string
  asked_at: string
  seen_at: string | null
  withdrawn: boolean
  waiting: boolean
  answer: string | null
  answer_name: string | null
  answer_text: string | null
  translated: boolean
  photo: string | null
  /** What the model makes of a photo sent as an answer. */
  reading: { target?: string | null; name?: string | null; confidence?: number | null; outcome?: string } | null
  answered_at: string | null
}

export interface ReadyQuestion { key: string; kind: 'photo' | 'choice' | 'words'; text: string; choices: string[] }

/** A question on the farmer's own screen (talk.for_farmer). */
export interface FarmerQuestion {
  id: number
  problem_id: number
  case_id: number
  key: string
  kind: 'photo' | 'choice' | 'words'
  question: string
  asked_by: string
  asked_at: string
  choices: { key: string; text: string }[]
  /** "Yes" is only useful with the name of what was sprayed. */
  wants_words: boolean
}

export interface ContactRow {
  id: number; case_id: number | null; kind: 'call' | 'visit'; outcome: 'reached' | 'no_answer'
  note: string | null; by: string; at: string
}

export interface Opinion {
  id: number; asked_by: string; adviser_id: number; adviser: string; note: string | null
  label: string | null; name: string | null; reply: string | null; answered_at: string | null
  /** Asked two days ago and not answered: somebody else may be asked. */
  overdue?: boolean
}

export interface Sign {
  source: 'field' | 'weather' | 'stage' | 'trap' | 'nearby' | 'history'
  supports: boolean
  text?: string
  answer?: string
  days?: number
  needed?: number
  stage?: string
  count?: number
  km?: number
}

/** What speaks for and against each likely cause (app/evidence.py). */
export interface Evidence {
  candidates: { target: string; name: string; signature: string; photo: string | null; confidence: number | null; signs: Sign[] }[]
  ask: { key: string; question: string; yes: string; no: string }[]
  /** Labels the farmer's own field check speaks against, and the question. */
  ruled_out: Record<string, string>
  /** The label the form may start from; null when the model was not sure. */
  suggested: string | null
}

export type VerdictReason = 'photo' | 'field_answer' | 'weather' | 'nearby' | 'farmer_call' | 'visit' | 'lab' | 'experience'

export interface TodayItem {
  kind: 'worse' | 'replied' | 'opinion' | 'opinion_back' | 'no_reply' | 'better' | 'silent' | 'lab_late' | 'unseen'
  farm_id: number; farmer: string; village: string | null; district: string; crop: string; name: string | null
  since: string | null; case_id?: number; followup_id?: number; unread: boolean; by?: string | null
}

/** Which farmers need this officer today, and what came of their verdicts. */
export interface TodayList {
  items: TodayItem[]
  total: number
  after: { days: number; given: number; improved: number; no_change: number; got_worse: number
    not_tried: number; no_answer: number; not_due: number }
}

export interface CaseBundle {
  case: CaseBrief & { created_at: string | null }
  farm: Farm & FarmerContact
  verdict: CaseVerdict | null
  problem: { id: number; severity: string; status: string }
  photos: string[]
  heatmaps: (Heatmap | null)[]
  model: {
    version: string | null; is_stub: boolean | null; gate_reason: string; hypotheses: TargetView[]
    /** How the model now deployed reads the photo, when the queue was re-read
     *  after a model shipped. A suggestion for the officer; the farmer has not
     *  been told anything about it. */
    live_reading?: LiveReading | null
  }
  doubt_doctor: { question: string; answer: string; cue_id: string }[]
  /** What the farmer wrote when they escalated this, in their own words. */
  farmer_report: { question: string; answer: string }[]
  followups: { due_on: string; response: string | null; treated?: Treated | null; on?: string | null; by_phone?: boolean }[]
  trap_readings: {
    target: string
    recorded_on: string
    count: number
    traps: number
    nights: number
    per_trap_night: number
  }[]
  recent_alerts: AlertView[]
  farm_history: { final_label: string; verdict: string; on: string | null }[]
  /** What the farmer has put on the field this season, newest first. */
  sprays?: Spray[]
  /** The farmer's last word on this case, and whether the officer has read it. */
  news?: CaseMarks
  /** Their last answer about the crop was "better": the case may be closed on it. */
  says_better?: boolean
  conversation?: CaseMessage[]
  contacts?: ContactRow[]
  opinions?: Opinion[]
  may_ask_colleague?: boolean
  /** This officer was asked for a view: they read the case and decide nothing. */
  advising?: boolean
  /** A view is waited for from the officer reading this, whether or not the case is also theirs to work. */
  my_opinion_asked?: boolean
  /** Closed on the farmer's word that it is better, with no verdict. */
  closed_better?: { by: string | null; at: string | null } | null
  evidence?: Evidence
  candidate_labels: TargetView[]
  icar_referral: IcarTech[]
  satellite: CaseSatellite | null
  /** The plant clinics this sample can go to, the farmer's district first. */
  labs: PlantClinic[]
  lab_referral: LabReferral | null
}

export interface Summary {
  generated_at: string
  includes_demo_data: boolean
  model: { is_stub: boolean; model_version: string }
  totals: {
    farms: number
    diagnoses: number
    open_cases: number
    awaiting_lab: number
    resolved_cases: number
    confirmed: number
    corrected: number
    field_accuracy: number | null
    alerts_issued: number
    alerts_answered: number
    alerts_found: number
    referred_to_lab: number
    /** The office's own broadcasts, counted apart from the risk engine's warnings. */
    advisories_sent: number
    advisories_answered: number
    advisories_found: number
  }
  /** A random sample of advice the model gave on its own, checked by an officer. */
  audit: {
    waiting: number
    reviewed: number
    agreed: number
    corrected: number
    agreement: number | null
    rate: number
    rate_unproven: number
  }
  gate_outcomes: Record<string, number>
  escalation_reasons: Record<string, number>
  alerts_by_trigger: Record<string, number>
  by_district: {
    district: string
    farms: number
    confirmed: number
    suspected: number
    open_cases: number
    active_high_alerts: number
  }[]
  top_targets: { target: string; name: string; crop: string; confirmed: number; suspected: number }[]
  accuracy_by_label: { model_label: string; name: string; confirmed: number; corrected: number }[]
}

export interface Hotspots {
  points: {
    problem_id: number
    lat: number
    lon: number
    district: string
    crop: string
    target: string | null
    name: string | null
    /** 'other': an expert said it is none of the problems we know; no ring. */
    status: 'confirmed' | 'suspected' | 'awaiting_expert' | 'other'
    on: string | null
    farm_id: number
    farmer_name: string
  }[]
  active_alerts: {
    lat: number
    lon: number
    district: string
    crop?: string
    target: string
    name: string
    level: string
    trigger: string
  }[]
  radius_km: number
  days?: number
  crop?: string | null
  target?: string | null
}

export interface ModelCard {
  is_stub: boolean
  model_version: string
  backbone?: string
  head?: string
  classes?: string[]
  temperature?: number
  trained_at?: string
  dataset?: string
  split?: { train: number; val: number; test: number }
  test?: { accuracy: number; precision: number; recall: number; f1: number; ece_before: number; ece_after: number }
  gate_on_test?: {
    n: number
    advise_pct: number
    clarify_pct: number
    escalate_pct: number
    accuracy_when_advised: number | null
    clarify_pair_contains_truth: number | null
  }
  benchmark?: { model: string; val_f1: number; accuracy: number; precision: number; recall: number; f1: number }[]
  /** Says what the benchmark rows were measured on: an earlier, ICAR-only run. */
  benchmark_note?: string
  /** ml/evaluate.py: the app's own decision replayed on test photos that no
   *  training step, confidence bar or photo check used. */
  measured?: ModelMeasured | null
  /** How many deploy checks this model was recorded passing. */
  deploy_checks?: number
  /** Whether the two photo screens are loaded; without them every photo goes to an expert. */
  photo_checks?: { familiarity_enabled: boolean; other_plant_check_enabled: boolean }
}

/** One set of photos through the photo checks and the gate. */
export interface MeasuredTally {
  n: number
  advise: number
  right: number
  retake: number
  escalate: number
  clarify: number
  top1: number
  advise_pct: number | null
  /** Right when it answered; null when it answered none. */
  precision: number | null
  /** 95% Wilson interval for precision. */
  precision_ci: [number, number] | null
}

export interface ModelMeasured {
  date: string
  reported_on: string
  fitted_on: string
  overall: MeasuredTally
  icar_field: MeasuredTally
  by_crop: Record<string, MeasuredTally>
  /** Classes with fewer than config.MIN_TEST_PHOTOS test photos: never advised on their own. */
  learning: Record<string, number>
  /** Classes answered on their own that were right less than 95% of the time
   *  on the test photos at the bar chosen for them on validation photos. */
  below_target?: Record<string, { advised: number; right: number }>
  /** Photos of plants that are none of the four crops. */
  other_plants: MeasuredTally
  other_plants_before?: { n: number; advise: number } | null
  /** Kinds of plant left out of the other-plant bank: what a weed the check has never been shown gets. */
  other_plants_absent_from_bank?: Record<string, { n: number; advise: number }> | null
  /** The test photos with no near copy in training: the fairer score. */
  no_near_copy?: MeasuredTally | null
}

export interface CropInfo {
  id: string
  name: string
  photo_diagnosis: boolean
  /** > 0 for a transplanted crop (rice): the days its nursery takes, and the
   *  reason the form has to ask whether a date is the sowing or the planting out. */
  nursery_days: number
  stages: { key: string; name: string; das: [number, number] }[]
}

export interface OutlookRow {
  target: string
  name: string
  crop: string
  farms: number
  districts: string[]
  high: number
  triggers: Record<string, number>
  found: number
  inspected: number
  icar_inputs: IcarTech[]
  /** Catalogued for this problem but not on the register for its crop: the
   *  farmer's spray check refuses it, so it is not to be ordered. */
  icar_withheld?: { input: string; why: string }[]
}

// --- Live field walk ----------------------------------------------------------

export interface LiveRisk {
  target: string
  name: string
  level: 'low' | 'medium' | 'high'
  trigger: string
  reason: string
  check: string[]
  prevention: { avoid: string[]; do: string[]; icar: string[] }
}

export interface LiveContext {
  location: { lat: number; lon: number; source: 'gps' | 'farm'; accuracy_m: number | null; km_from_farm: number; far_from_farm: boolean }
  weather_now: {
    temp_c: number | null; rh_pct: number | null; rain_mm_1h: number | null; wind_kmh: number | null
    text: string | null; station: string | null; source: string; observed_at: string | null
  } | null
  forecast: { days: number; rain_mm: number; rh_max: number | null; t_min: number | null; t_max: number | null; source: string } | null
  soil: {
    ph: { value: number; how: 'measured' | 'card' | 'estimated'; source: string; on: string | null; band: string; soc_g_per_kg?: number | null } | null
    moisture: { value_pct: number; how: 'measured' | 'estimated'; source: string; deeper_pct?: number | null; temp_c?: number | null } | null
  }
  crop: { id: string; name: string; stage: string; stage_name: string; das: number; photo_model: boolean }
  risks: LiveRisk[]
}

export interface LiveGuide {
  step: string | null
  kind?: 'scene' | 'plant' | 'close' | 'base'
  index: number
  total: number
  need?: number
  got?: number
  text?: string
  /** Video mode: frames read so far, how many passed the quality gate, and how
   *  many the model could actually read. A video has no steps to be at, so
   *  these stand in for the step counter. */
  read?: number
  clear?: number
  kept?: number
  /** Why a video gave almost nothing, when it did: 'not_crop', 'too_dark',
   *  'hold_steady', 'show_crop'/'come_closer', 'move_a_little'. Null when the
   *  reading was good enough that there is nothing to explain. */
  why_thin?: string | null
}

export interface LiveFrameReply {
  type: 'frame'
  seq: number
  quality: { ok: boolean; hint: string | null; hint_text: string | null; sharp: number; bright: number; veg: number } | null
  counted: boolean
  advanced: boolean
  live: { top: { target: string; name: string; confidence: number }[] } | null
  guide: LiveGuide
  /** Video mode: what this frame came to. */
  mark?: LiveMark
}

/** What one frame of a video came to: 'h' a healthy reading, 'p' a problem
 *  glimpsed, 'c' a clear close-up with no model to read it, 'o' another crop,
 *  'x' passed over (dark, blurred, too far, the same view again, not a crop). */
export type LiveMark = 'h' | 'p' | 'c' | 'o' | 'x'

/** How the looking itself went, kept with the result. */
export interface LiveReading {
  mode: 'walk' | 'video'
  /** Walk: views the farmer could not get. */
  skipped?: string[]
  /** Video: frames read, frames that passed the quality gate, frames the model could read. */
  read?: number
  clear?: number
  kept?: number
  why_thin?: string | null
  /** Video: [seconds into the file, mark] for every frame read, in order. */
  marks?: [number, LiveMark][]
  /** What the camera mostly showed, when it was not this field's crop. */
  other_crop: { crop: string; name: string; views: number; text: string } | null
}

export interface LiveFinding {
  target: string
  name: string
  views: number
  strong_views: number
  confidence: number
  problem_id: number
  evidence?: string[]
  /** Video: seconds into the file where this was seen. */
  moments?: number[]
  advisory?: Advisory
  settled_by_answer?: boolean
  reason?: string
  case?: CaseBrief
}

export interface LiveSummary {
  scan_id: number
  verdict: 'all_good' | 'risk' | 'found' | 'check' | 'unclear' | 'no_model'
  context: LiveContext
  seen: LiveFinding[]
  possible: LiveFinding[]
  expert_case: CaseBrief | null
  stats: { frames: number; good_frames: number; classified_views: number; healthy_views: number; other_crop_views: number }
  model_version: string
  photo_model: boolean
  speech: string
  reading: LiveReading
}

// --- Weather, notices and notifications -------------------------------------

export type Severity = 'warning' | 'advice' | 'info'
export type SprayStatus = 'good' | 'caution' | 'avoid'

export interface WeatherAdvisory {
  id: string
  rule: string
  severity: Severity
  category: 'safety' | 'rain' | 'wind' | 'cold' | 'heat' | 'spray' | 'disease' | 'irrigation' | 'fog'
  title: string
  text: string
  do: string[]
  source: string
  valid_until: string
}

export interface WeatherNow {
  time: string | null
  temp: number | null
  feels: number | null
  rh: number | null
  dew: number | null
  precip: number | null
  prob_3h: number | null
  wind: number | null
  gust: number | null
  wdir: number | null
  uv: number | null
  uv_band: 'low' | 'moderate' | 'high' | 'very_high' | 'extreme' | null
  cloud: number | null
  vis: number | null
  pressure: number | null
  pressure_trend_24h: number | null
  code: number | null
  is_day: number | null
  station: string | null
}

export interface WeatherHour {
  t: string
  temp: number | null
  rh: number | null
  prob: number | null
  precip: number | null
  wind: number | null
  gust: number | null
  wdir: number | null
  uv: number | null
  cloud: number | null
  vis: number | null
  code: number | null
  is_day: number | null
  spray: SprayStatus
}

export interface WeatherDay {
  on: string
  tmin: number | null
  tmax: number | null
  rain: number | null
  prob: number | null
  rain_hours: number | null
  wind_max: number | null
  gust_max: number | null
  wdir: number | null
  uv_max: number | null
  sunshine_h: number | null
  radiation: number | null
  et0: number | null
  code: number | null
  sunrise: string | null
  sunset: string | null
}

export interface WaterBalance {
  available: boolean
  days?: number
  kc?: number
  et0_week?: number
  etc_week?: number
  rain_week?: number
  eff_rain_week?: number
  deficit?: number
  deficit_threshold?: number
  et0_today?: number | null
  etc_today?: number | null
  next3_rain?: number
  next3_useful_days?: number
  verdict?: 'irrigate' | 'dry' | 'hold_rain' | 'rain_due' | 'ok' | 'stop_stage'
  /** The farmer said they watered it today; `can_water` is false on a rainfed field. */
  /** Use and rain are counted from a watering inside the week, so they are no week's figures. */
  since_watering?: boolean
  watered_today?: boolean
  can_water?: boolean
}

export interface SprayHour {
  t: string
  status: SprayStatus
  reasons: [string, number | null][]
  wind: number
  gust: number
  prob: number
  temp: number | null
  reasons_text?: string | null
}

export interface WeatherView {
  /** Rain INSAT-3DS measured at this spot in the last 24 h (MOSDAC, ISRO). */
  sat_rain?: { mm: number; hours: number; coverage: number; latest: string; source: string } | null
  fetched_at: string
  stale: boolean
  /** Minutes since the server fetched this copy, and whether that is too old
   *  to say what the weather is now (the "now" panel and "spray now?" come
   *  back empty, and no warning was sent from it). */
  age_minutes?: number
  outdated?: boolean
  /** `rain` is set when ISRO's satellite rain replaced the model's. */
  source: { forecast: string; current: string | null; soil: string | null; et0: string; rain?: string }
  current: WeatherNow
  hourly: WeatherHour[]
  daily: WeatherDay[]
  soil: {
    temp_surface: number | null
    temp_6cm: number | null
    moisture: { depth: string; pct: number | null }[]
    ph: { value: number; how: 'measured' | 'card' | 'estimated'; source: string; on?: string | null; band: string } | null
  } | null
  water: WaterBalance
  spray: { now: SprayHour | null; windows: { start: string; end: string; hours: number; wind: number }[]; reasons_text: string | null }
  advisories: WeatherAdvisory[]
  crop: { id: string; name: string; stage: string; stage_name: string; das: number; kc: number | null }
  watch_for: { target: string; name: string; level: 'high' | 'medium' | 'low' }[]
  location: { lat: number; lon: number; district: string }
  seasonal: { group: string; name: string; targets: string[]; district_calls_this_month: number; state_share_this_month: number; calls: number }[]
}

export interface PesticideBaseline {
  available: boolean
  state: string
  source: string
  /** The source of the years before DPPQS's own, when the two are joined. */
  earlier_source?: string | null
  unit_note: string
  fetched?: string | null
  chemical: [string, number][]
  bio: [string, number][]
  india_chemical: [string, number][]
  latest_share_pct: number | null
  rank: number | null
  states_ranked: number
  /** The state's estimated demand, in tonnes of formulation: never compared
   *  with use, which states report partly in technical grade. */
  demand?: {
    chemical: [string, number][]
    bio: [string, number][]
    projected: { year: string; chemical?: number; bio?: number } | null
    unit: string
    note: string
  } | null
  /** What is sprayed across India, by kind and by ingredient. */
  sprayed?: {
    groups: { id: string; name: string; series: [string, number][]; change_pct: number | null }[]
    top: { name: string; group: string; series: [string, number][] }[]
    note: string
  } | null
}

export interface KccPanel {
  available: boolean
  month: number
  note: string
  source: string
  years: [number, number]
  coverage: Record<string, { calls: number; matched: number; matched_pct: number }>
  groups: {
    id: string; crop: string; label: string; calls: number; month_share: Record<string, number>; peak_months: number[]
    by_year: Record<string, number>; targets: string[]; target_names: string[]
    top_districts: { district: string; calls: number }[]; expected_this_month: number
  }[]
}

export interface NoticeItem extends WeatherAdvisory {
  notice_id: number
  created_at: string
  read: boolean
  active: boolean
}

export interface LiveEvent {
  /** 'verdict': an expert has answered a case this farm sent. It is the
   *  answer to a question the farmer asked, not a forecast, so it arrives
   *  whatever the hour and points at the verdict itself. */
  type: 'notice' | 'alert' | 'verdict' | 'followup' | 'question'
  id: number
  severity: Severity
  title: string
  body: string
  url: string
  /** The field it is about: one stream carries every field of the farmer. */
  farm?: number
}

export type EmailPref = 'warnings' | 'all' | 'digest' | 'off'

export interface Contact {
  email: string | null
  email_pref: EmailPref
  /** The address the account proved: the only one this field's mail may go to. */
  account_email: string | null
  phones: number
  email_delivery: 'live' | 'outbox'
}

export interface NdviScene { on: string; mean: number; p25: number; p75: number; source: string; cloud: number }
export interface SatelliteView {
  available: boolean
  reason?: string
  latest?: NdviScene
  previous?: NdviScene | null
  change?: number | null
  days_between?: number | null
  band?: 'sparse' | 'low' | 'moderate' | 'dense'
  drop?: boolean
  age_days?: number
  /** The satellite that took the latest scene, and the size of its pixels. */
  sensor?: string | null
  pixel_m?: number | null
  series?: NdviScene[]
  soil?: { moisture_pct: number; t0_c: number; t10_c: number; observed_at: string } | null
  polygon_ha?: number
  source?: string
}

// --- Sign-in -----------------------------------------------------------------

export type Role = 'farmer' | 'expert'
export type Irrigation = 'rainfed' | 'canal' | 'borewell' | 'open_well' | 'farm_pond' | 'drip' | 'sprinkler'

export interface Me {
  id: number
  role: Role
  name: string
  phone: string | null
  email: string | null
  lang: Lang
  is_demo: boolean
  /** One email switch for every field this person owns. */
  email_pref?: EmailPref
  /** An address typed at an SMS sign-up and not yet confirmed: nothing is
   *  sent to it until a code sent there comes back. */
  pending_email?: string | null
  /** A number typed at a sign-up whose code went by email, not yet proved by a
   *  text: no SMS goes to it, and it blocks nobody else's sign-up. */
  pending_phone?: string | null
  /** Farmers only: alerts by SMS, and whether this server can send any. */
  sms_pref?: 'warnings' | 'off'
  sms_available?: boolean
  /** When the account was made: a new farmer is offered the app tour. */
  created_at?: string | null
  farm_ids?: number[]
  profile: {
    state?: string | null
    district?: string
    taluka?: string | null
    village?: string | null
    total_land_acres?: number | null
    salutation?: string | null
    salutation_name?: string | null
    designation?: string
    designation_name?: string
    organisation?: string
    districts?: string[]
    /** The states those districts sit in, so a screen can say where this
     *  officer is watching without assuming one. */
    states?: string[]
    crops?: string[]
    specialities?: string[]
    languages?: Lang[]
    verified?: boolean
    /** Set by the post this officer holds. A supervisor may verify a colleague,
     *  route a district's backlog and move another desk's cases; an ordinary
     *  officer may not, so those controls are not offered to one. */
    supervisor?: boolean
    experience_years?: number
    employee_id?: string
    qualification?: string
    qualification_name?: string | null
    speciality_other?: string | null
    department?: string | null
    office_address?: string | null
    block?: string | null
    pincode?: string | null
    office_phone?: string | null
    joined_service_on?: string | null
    posted_since?: string | null
    reporting_name?: string | null
    reporting_designation?: string | null
    reporting_contact?: string | null
  } | null
}

export interface OtpSent {
  challenge_id: string
  channel: 'email' | 'sms'
  sent_to: string
  expires_in: number
  resend_in: number
  digits: number
}

export interface AuthOptions {
  districts: string[]
  crops: { id: string; name: string }[]
  languages: { code: Lang; name: string }[]
  irrigation: Irrigation[]
  salutations: { id: string; name: string }[]
  designations: { id: string; name: string }[]
  departments: { id: string; name: string }[]
  qualifications: { id: string; name: string; group?: string | null }[]
  specialities: { id: string; name: string }[]
  otp: { digits: number; minutes: number; channel: 'email' | 'sms'; sms?: boolean }
  demo_login: boolean
  /** Cloudflare's public half. Null means no box is shown and none is required. */
  turnstile_sitekey: string | null
}

// --- Krishi, the in-app helper -------------------------------------------------

export interface KrishiChip {
  id: string
  text: string
}

/** A language an answer can come back in. Odia ('od') is read and written,
 *  but is not one of the app's languages: the voice cannot speak it. */
export type AnswerLang = Lang | 'od'

export interface KrishiAnswer {
  /** The language Krishi answered in: the one the farmer wrote in. */
  lang?: AnswerLang
  /** The same answer in proper script, for the voice, when `text` is romanised. */
  speak?: string
  topic: string | null
  score: number
  text: string
  steps: string[]
  go: { to: string; label: string }[]
  suggestions: KrishiChip[]
}

// --- Where the farm is ---------------------------------------------------------

export interface StatePlaces {
  name: string
  districts: { name: string; local: string | null }[]
}

/** The place at a point. `source` says whose answer it is: OpenStreetMap's
 *  data must be credited wherever it is shown. */
export interface PlaceAt {
  state: string | null
  district: string | null
  village: string | null
  source: 'bigdatacloud' | 'osm' | null
}

export interface PlaceHit {
  name: string
  taluka: string | null
  district: string | null
  state: string | null
  lat: number
  lon: number
}

/** A held-out test photo offered on a demo field's Scan screen. */
export interface SamplePhoto {
  url: string
  true_class: string
  /** What it shows, from the knowledge base, in the language asked for. */
  name: string
  source: string
  source_name: string
  /** The path the live gate takes on it (ml/sample_outcomes.py), when known. */
  expected: 'advise' | 'clarify' | 'escalate' | 'retake' | null
}

/** What farmers said at day four, by problem (office.followup_outcomes). */
export interface FollowupOutcomes {
  days: number
  silent_after_days: number
  totals: { due: number; answered: number; improved: number; no_change: number; got_worse: number; not_tried?: number; silent: number }
  by_target: { target: string; name: string | null; due: number; answered: number; improved: number; no_change: number;
    got_worse: number; not_tried?: number; silent: number }[]
  silent: { farm_id: number; farmer: string; village: string | null; district: string; name: string | null;
    due_on: string; days_overdue: number }[]
}

/** The latest texts to and from farmers, numbers masked (office.sms_recent). */
export interface SmsRecent {
  backend: 'off' | 'outbox' | 'msg91' | 'twilio'
  items: { id: number; at: string; direction: 'in' | 'out'; kind: string; status: string; number: string;
    farmer: string; district: string
    /** Only for a text we sent: what a farmer wrote is never shown. */
    body: string | null
    /** What a farmer's reply was read as: improved | no_change | got_worse, or on | off for a switch. */
    understood: string | null }[]
}
