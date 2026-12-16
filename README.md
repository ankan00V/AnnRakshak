# AnnRakshak

**Early detection and management of crop diseases and pest infestations.**

*Anna*, the harvest. *Rakshak*, its protector.

A farmer photographs a sick plant, or walks their field on a video call with
the AI, or gets a "go and look here" alert before anything is visible. They get
safe, cited advice in their own language, or one field question when the model
is torn between two diseases, or a KVK expert — never a guess. Every expert
verdict updates the farmer, warns the farms around them, and reaches the
district office the same minute.

That last part is the point. A plant-identification app tells one person what
they are holding. This is built so that a disease found in one field becomes a
district's early warning: the farmer's phone is the sensor, the expert is the
check, and the agriculture office is the one who can act at scale.

## 🌾 AnnRakshak — Project Demo

https://github.com/user-attachments/assets/5f8567ad-7b39-4b0e-b462-34a522b31956

## Two apps, one system

| | Who | What it is |
|---|---|---|
| `/app` | Farmer | A PWA in ten languages: diagnose from a photo, walk the field on a live call, hourly weather and spray windows, alerts with tasks, history, their own record to correct. **Krishi** sits in the corner — 55 help topics plus seven answers read from their own field. |
| `/officer` | KVK scientist, agriculture officer, agronomist | One console for the district: today's work, the case queue (review a bundle, confirm / correct / refer to a lab), a hotspot map, advisories to issue, the input indent, model gaps, staff, their own record. **Darpan** answers 15 kinds of question about the district from its own rows — never from the model's imagination. |

There used to be two consoles — a case queue at `/expert` and a dashboard at
`/officer` — and an officer could reach one without ever finding the other.
`/expert` now redirects into the queue where it belongs. One sign-in, one
navigation.

An officer's post decides what they may do: a taluka or district Agriculture
Officer and a KVK scientist supervise — they route a backlog, move another
desk's cases and verify a new colleague. Everyone else advises. The screens
offer only what the signed-in desk can actually do.

## What's built — mapped to the problem statement

| PS asks for | Where it lives |
|---|---|
| Image-based symptom identification | `ml/train.py` → EfficientNetV2-S, **46 classes over 45 advisory targets, all four crops** (rice, maize, cotton, soybean); `/api/farms/{id}/diagnose` |
| Real-time field scouting | **Live field check** (`/app/live`), one route per device. On a phone, a video call with the AI over a WebSocket: it tells the farmer where to point the camera (field, plant, leaf top and underside, base, a second spot) and coaches bad frames — spoken, in all ten languages. On a laptop, where there is no camera to carry down a row, the same engine reads an uploaded clip instead: frames straight through, no steps indoors that nobody can follow, and when a clip yields nothing it names the wall it hit (not a crop, one spot only, too dark, blurry, too far) rather than reporting a clean field. Either way it reports only problems seen in two or more separate close-ups — a video gets no easier bar than a walk — and the result keeps how the looking went: a timeline of the video with the seconds each problem was seen at, how many frames were readable, which views a walk skipped, and a plain sentence when the footage was a different crop from the field's. A dropped line does not cost the walk or the read: the session is held, the phone or the browser dials back in and carries on, and an answer lost on its way back is given again rather than saved twice. On a slow link the phone sends smaller frames (measured: 40% fewer bytes, same answer on 158 of 160 photos). The result also carries weather now, soil pH (sensor → Soil Health Card → SoilGrids), modelled soil moisture, and forecast risks. Nothing is recorded except evidence photos of a problem. |
| Pest-trap or sensor inputs | Trap counts vs ICAR-CICR action levels; field-sensor readings override the district forecast (`/traps`, `/sensor`) |
| Weather-based risk forecasting | `engine/risk.py` — Open-Meteo window + crop stage + farm history + IMD rainfall normals |
| When the crop will actually be ready | `engine/phenology.py` — growing-degree-days from this field's own temperatures, not a flat "rice is 160 days". Observed (the satellite saw the canopy go) beats thermal beats calendar, and a thermal guess is clamped to the crop calendar's range |
| Geospatial hotspot mapping | Officials' map: confirmed / awaiting-expert / AI-advised cases, 5 km spread radius, active risk alerts |
| Expert validation | `/officer/queue`: pre-packed case bundles with Grad-CAM and the farm's history, confirm / correct / refer to a lab, a three-minute timer. Cases route by district, speciality and current load, and the farmer is told what the expert said — in the app the same second and as a phone notification, in their own language, whatever the hour — instead of having to reopen the app and find History themselves |
| Multilingual advisories | Ten languages, following the farmer's saved choice: Marathi, Hindi, English (hand-authored) + Bengali, Tamil, Telugu, Kannada, Malayalam, Gujarati, Punjabi (machine translated once with AI4Bharat IndicTrans2 / Sarvam-Translate, placeholders checked, pending native review). The spray check's warnings are never machine translated into the seven: there they show in English, labelled as such, until a named native speaker approves each line (`review_translations.py --import --reviewer NAME --native-speaker-approved`); an AI's check of a back-translation, or a sheet imported under a translation engine's name, unlocks nothing. The live call's camera guidance and its coaching hints are in the same ten, not English-for-seven. Voice in each: Bhashini (MeitY), Sarvam as fallback |
| Weather-based alerts in real time | Hour-by-hour weather and **15 weather→action rules** (lightning, heavy rain, gusts, frost, heat at flowering, fungal weather, spray window, irrigation by FAO-56 water balance — a rainfed field is never told to irrigate…) — in the app instantly, as phone notifications, by email, and **by SMS for a basic phone**. An outbreak an expert confirms nearby and an officer's advisory go out the moment they are made, not at the next half-hourly sweep |
| Crop health from space | Satellite greenness (NDVI, Sentinel-2/Landsat 8) and soil moisture per field; a greenness drop becomes an alert, and a canopy collapse ends the season |
| Farmer demand signal | 262,778 Kisan Call Centre plant-protection calls from Maharashtra, 2010–2025 (cotton 182,376 · soybean 54,675 · maize 17,748 · rice 7,979), 135,342 of them matched to a pest group — when and where farmers actually ask about each one |
| IPM + safe input usage | Advice ladder is cultural → biological → chemical, enforced at load and at composition; veto-only spray check |
| Referral to extension / labs | Escalation queue with the time an officer must answer by (the farmer is told "by 6 pm today", never a made-up number of minutes), lab-referral flag, Kisan Call Centre one-tap call. The officer is emailed and pushed when a case lands on their desk, warned an hour before it moves on, and the clock runs in working hours only |
| Follow-up monitoring | Day-4 check-in, and the question is actually asked: on the day it falls due the farmer is reminded once, outside quiet hours, in the app, on their phone and by SMS (reply 1, 2 or 3). "Got worse", or "the same" twice in a row, re-escalates automatically. Officers see better / same / worse by problem, and the fields that never answered, on Today and from Darpan |
| Learns from field confirmations | Capped per-district prior + confirmed-vs-corrected field accuracy (not retraining — stated as such) |
| Dashboards for officials | `/officer`: seven tabs plus Darpan — Today, Queue, Map, Advisories, Inputs, Model & gaps, and Officers (supervisors only). KPIs, gate breakdown, risk outlook, district table, IMD rainfall vs normal, MoSPI pesticide baseline, input indent, model card |
| Linking a diagnosis to the wider world | 43 of 48 knowledge-base targets carry their **EPPO code** — the identifier that survives a scientific name changing, and what links a verdict to pesticide registrations. The five without one have no single organism to name |
| Reaching farmers without a smartphone | **SMS** (`app/sms.py`): sign-in codes, weather warnings, high-risk and outbreak alerts, the expert's answer with its first step (a short form written for each problem in `kb/advisories.json`, so it fits the DLT template's slot on MSG91 too) and the Kisan Call Centre number, and the day-4 question — answered by texting back 1, 2 or 3 (`/api/sms/inbound`). Built and tested; MSG91 sending needs the DLT templates in `sms.DLT` registered. For a demo, `SMS_BACKEND=outbox` writes each message on the server and the officer's Today page shows every text in and out |
| Help inside the app | **Krishi** for farmers (55 authored topics, 7 live answers from their own field, pest and disease questions answered from the advisories, understands English/Hindi/Marathi/Hinglish, speaks and listens) and **Darpan** for officers (15 intents, answered only from the district's own rows). Both work with no language model at all. With one (Groq), it reads messy questions and phrases the app's own lookups — **grounded generation**: an answer naming a number, an amount (checked with its unit: "2 g" is not the field's "2 acres"), a pesticide (any ingredient India's register, consumption returns or banned list records, DDT included, in Latin letters or in Devanagari) or one of the trade names the Kisan Call Centre's answers use, or a pest or disease that no lookup returned is thrown away for the fixed answer; a chemical comes only from the advisory's CIB&RC-checked ladder, last; and the farmer's name, phone, email and village never leave the server: everything the model is sent, the question as typed included, carries a marker in their place (Darpan's, every name and village in the records, and in the officer's question a misspelt one or a first name alone too), and the server writes them back after the check |
| Two roles, signed in | Farmers and experts sign up with different questions — a farmer's village, GPS field location, crop, sowing date, area, water source and Soil Health Card pH set up their advice; an expert's designation, organisation, staff ID, qualification, experience, districts, crops, specialities and languages decide which cases reach them, and their post decides their authority. One-time codes by email (hashed), HttpOnly sessions, every call checks who is asking (`app/auth.py`) |

## Principles that are enforced in code

- **Never a confident wrong answer.** One gate (`engine/gate.py`) returns exactly one of advise / clarify / escalate / retake. Tests cover every band.
- **Uncertainty is shown.** The farmer sees the confidence against the gate's own thresholds, and the alternatives.
- **Chemical last.** The knowledge base refuses to load a ladder that isn't cultural → biological → chemical.
- **Veto, never endorse.** The spray check has no vocabulary for "safe".
- **A model phrases, the app decides.** Krishi's and Darpan's model-written answers are checked in code before anyone reads them (`app/grounding.py`): every number, amount (number and unit together), pesticide or trade name (in Latin letters or Devanagari) and pest or disease name must come from the app's own lookups — the farmer's question is not evidence. A trade name the KCC answers never use, or a pesticide whose Devanagari spelling is too short to tell from ordinary words ("फोरेट"), rests on the model's instructions alone. A description of symptoms never gets one name back: two or more candidates, or a photo.
- **Every alert carries a task.** The database refuses an alert without inspection tasks.
- **Labelled stub.** Without a trained model the API says `is_stub: true` and the app shows a banner.
- **Your farm is yours.** A farmer sees only their own fields; an expert's verdict carries their signed-in name, not a typed one.
- **A checkpoint the database cannot record is refused at load**, rather than failing one farmer's photo at a time — a model's name and labels both grow as datasets are folded in, and that has cost a day of diagnoses before.
- **A place name from someone else's database is dropped if it does not fit**, not cut. Half a village's name is a different village.

## The model, measured

Held-out ICAR test set (126 photos never seen in training, duplicates removed
before splitting). Full report: `ml/reports/MODEL_REPORT.md`, written by the training
run — like every other `.md` outside this file it is kept on the machine that made
it rather than committed, so the numbers below are the published record.

| Method | Test accuracy | Macro-F1 |
|---|---|---|
| DenseNet201 + ANN head, frozen (paper 2's approach) | 81.7% | 0.818 |
| EfficientNetV2-S + ANN head, frozen | 82.5% | 0.823 |
| MobileNetV3 + ANN head, frozen | 79.4% | 0.791 |
| **EfficientNetV2-S fine-tuned (paper 1's approach)** | **89.7%** | **0.896** |

Deployed (8 Oct 2026):
`icar+extra+more+paddy+asdid+local+cotton+thin-efficientnet_v2_s-warmstart` —
continual learning from the model above, now **46 classes over 45 advisory
targets across all four crops**. On the same 126 held-out ICAR photos: **88.9%**
top-1, macro-F1 0.64 (many newer classes have only a handful of test photos
each, which is what pulls the macro average down). Calibration error
**0.102 → 0.056**. The gate advises on **87.3%** and is **right 97.3%** of those
times; 12.7% come to an expert. All **14 deploy checks** passed, including the
background-swap recall bar each lab-trained class must clear.

**End to end, as a farmer uses it** (`ml/live_eval.py` → `ml/reports/LIVE_EVAL.md`;
real API, real gate, held-out images only; last run 17 Oct 2026):

| | Result |
|---|---|
| Photo diagnosis, 2,329 held-out photos | advised 65%, **right on 96.0%** of those; the rest get one field question, a retake, or an expert |
| — ICAR field photos alone (126) | advised 80%, **right on 98.0%** |
| — the newer lab-sourced classes (2,203) | advised 65%, right on 95.9% |
| Live video call, one full walk per class (47 classes) | **45 right, 2 cautious, 0 wrong** |

**How that number was earned.** The run before it advised on 74% and was right
on 89.4%: the model had grown from 20 classes to 46 and the per-class bars in
`config.TARGET_GATE` had not been measured since. `ml/tune_gate.py` puts all
6,254 held-out images through the deployed model and asks, for each class, the
lowest confidence bar that reaches 0.95 precision and what recall that costs.
Fifteen classes now carry a bar of their own — rice downy mildew went
0.692 → 0.863, rice blast 0.807 → 0.975 — and the file records the numbers
behind every entry. The app advises less often and is right far more of the
time when it does.

~50 photos per class for the ICAR set, fewer for some newer classes — treat
per-class numbers as indicative. Field accuracy is tracked separately, from
expert verdicts.

## Layout

```
backend/            FastAPI app (port 8010)
  app/engine/       gate, doubt doctor, advisory, risk, phenology, weather, agromet,
                    satellite, livescan, assign, prior, vision, model, label check
  app/routers/      auth, farmer, expert, officials, krishi, darpan, live, weather, geo
  app/              erasure (the farmer's half of consent), redecide (re-read the queue
                    when a model ships), notify, watch, office, mosdac, turnstile
  kb/               48 targets with EPPO codes, 48 advisories, 25 cues, 30 pesticides,
                    risk rules, IMD rainfall normals, MoSPI pesticide baseline,
                    ICAR technologies, KCC signals, Krishi's 55 topics
  tests/            620 tests for the guarantees above (7 skip off Postgres)
  seed.py           demo districts, farms and officers
  demo_story.py     plays a history through the real API on held-out ICAR photos
frontend/landing/   React 19 + Vite: landing (/), farmer PWA (/app),
                    district office and case queue (/officer)
ml/                 train.py, tune_gate.py, live_eval.py, build_familiarity.py,
                    composite.py, reports/ (model report, live eval, confusion, Grad-CAM)
data/               ingest_*.py per source (raw data, and the dataset write-ups
                    themselves, are gitignored)
docs/               not published: only READMEs are committed (.gitignore), so the
                    integration notes, demo script and semester report stay on the
                    machine that made them
```

## Run it

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r ml/requirements.txt   # API + training/ingest deps (API alone: backend/requirements.txt)
cp .env.example .env              # add SARVAM_API_KEY for voice
.venv/bin/python data/ingest.py   # needs the datasets in data/raw — see data/DATASETS.md (local)
.venv/bin/python ml/train.py      # ~1 h on an M-series Mac (MPS); writes ml/artifacts/
.venv/bin/python ml/sample_outcomes.py   # tags demo photos with the path the gate takes
.venv/bin/python backend/seed.py --reset
.venv/bin/uvicorn app.main:app --port 8010 --app-dir backend
npm install && npm run dev:landing   # http://localhost:5173
```

The live field call needs the camera, and `getUserMedia` only runs in a secure
context — so to try it on a real phone over the LAN, give Vite a certificate:

```bash
mkdir -p frontend/landing/.certs && cd frontend/landing/.certs && mkcert -cert-file dev-cert.pem -key-file dev-key.pem localhost 127.0.0.1 ::1 <your LAN IP>
```

Vite serves HTTPS when those two files exist and plain HTTP when they do not,
so nobody who only wants the dashboards has to bother. The desktop route is
video upload, which needs no camera and no certificate.

Optional: `.venv/bin/python backend/demo_story.py` to fill the dashboards by
running the real flows.

**Giving a demonstration.** "Try the demo" is read-only: four shared fields that
every visitor is handed, where a sample photo opens as an unsaved example and
Krishi and Darpan send the visitor to register. Do not present from it. A live
demonstration is given from presenter accounts instead — ordinary, verified
accounts (one farmer per crop, and a supervisor officer for their districts)
that sign in with an emailed code like anyone's.

Give the demonstration a database of its own. The seed below resets the
database, and `seed.py` refuses `--reset` and `--presenter` on anything but a
SQLite file or a server on this machine: a `.env` pointing at the shared cloud
database would otherwise lose every table, and real farmers' cases could be
routed to a presenter officer nobody is (`--on-shared-database HOST`, typing
that database's host, is the only way past it). Export the variable once, in
the shell that runs the seed, the backend and `--code` (it wins over `.env`):

```bash
export ANNRAKSHAK_DB_URL=sqlite:///$PWD/backend/.data/demo.db
.venv/bin/python backend/demo_story.py --presenter   # reseed, story on the demo line, presenter accounts
.venv/bin/python backend/seed.py --check             # on the morning: every field growing, with neighbours?
.venv/bin/uvicorn app.main:app --port 8010 --app-dir backend
.venv/bin/python backend/seed.py --code presenter-rice@annrakshak.test   # the code just asked for
```

Sowing dates count back from the day of the seed (`--season-day N` puts every
crop N days in; `seed.py --help` says which N keep every neighbour sown and
short of maturity), and every field has three same-crop neighbours within 2 km, so a
confirmed case warns somebody. `--presenter-email you@example.com` sends the
codes to one real inbox, plus-addressed per account, instead of the outbox.
Production refuses to seed presenter accounts. Give each presenter account its
own device, or its own browser on the laptop: a browser holds one sign-in for
every ordinary window it has open, so signing a second account in to another
window turns the first one into it too. Sign in on the morning: a presenter
session lasts a working day.

The live field check has two routes, and both are rehearsed end to end, once,
offline on your own hotspot (venue Wi-Fi often keeps devices from seeing each
other) before going on stage:

- **On the phone, the real route.** The phone walks a real plant with the
  camera, so the frontend must be on HTTPS on the LAN: make the mkcert
  certificate above with the laptop's LAN IP, install mkcert's root CA on the
  phone (`mkcert -CAROOT`, copy `rootCA.pem` over, trust it in the phone's
  settings), open `https://<laptop LAN IP>:5173` and check the camera opens.
  Sign the rice presenter in there.
- **On the laptop, if the phone fails.** The laptop has no camera walk; its
  live check reads an uploaded clip. Record 20–30 s on the phone of a real leaf
  with a visible problem (top, underside, a second spot), copy it to the
  laptop, and upload it from a presenter farmer signed in to a second browser.
  Say what it is: the same engine reading a recording.

For the photo check, copy three or four held-out test photos (from
`ml/artifacts/split.json`, never a training photo) into the phone's gallery: one
that advises, one that asks a question and one that goes to an expert
(`ml/artifacts/sample_outcomes.json` says which). A webcam pointed at a leaf on
the laptop is not a route: there is no camera walk there.

Tests: `cd backend && ../.venv/bin/python -m pytest -q` — always on the
deterministic stub, never the paid voice API.

The suite also runs against a real Postgres, which CI does on every push:

```bash
createdb annrakshak_test
ANNRAKSHAK_TEST_DB_URL=postgresql://localhost/annrakshak_test ../.venv/bin/python -m pytest -q
```

SQLite ignores a declared VARCHAR length and cannot alter a column type, so the
migrations in `app/db.py` never execute under it — and a column too narrow for
real data cannot fail. Both have cost a production bug. The override is refused
unless the database is plainly disposable, because the suite drops every table
it finds.

## What a farmer can do with their own data

Consent at sign-up is half a bargain. The account menu holds the other half:

- **Download everything we hold** — a PDF report in the farmer's own language,
  carrying the app's stamp: the account, the profile, every field and past
  season with the farmer's own notes, every problem, every photograph (as a
  picture, with what the app told them), their answers and field notes, the
  advice they were given, what an expert said about their field, follow-ups,
  live walks with where they stood, trap and sensor readings, every alert,
  weather warning, email and SMS both ways, the phones that get their warnings
  and every sign-in. `erasure.EXPORTED` maps each table to its section, and a
  test fails on any table that points at a person and is in nobody's copy.
  It is a document rather than a data dump because the person who asked is the
  person who has to be able to read it: diseases, crops, statuses and dates are
  words in their language, not codes. Devanagari and the other seven Indic
  scripts are shaped with HarfBuzz and drawn from fonts that ship with the app,
  since a container has none and the farmer's own language rendering as broken
  pieces would be worse than English (`app/report.py`).
- **Delete my account** — the person is erased. Name, phone, email, village,
  the fields' coordinates, the sessions, the push subscriptions, the record of
  our emails and texts, their season history and notes, what an expert wrote
  about their field, and every photograph, as files on disk and not only rows —
  the copies taken for model training too. Deleting a single field removes its
  photographs the same way.

**Who else sees anything, and what.** Some answers need an outside service,
and the sign-up screen names each before the consent box is ticked (the same
list is under "What we keep" in the account menu). Each gets only what its
answer needs. Finding a village from the phone's location is the one that
touches the farmer's doorstep, so the point leaves the phone rounded to three
decimals (about 110 m), and only when the farmer presses "Use my location",
under a line saying who is asked. BigDataCloud's free geocoder is a client-side
service, so the farmer's browser calls it; when it gives nothing the server asks
OpenStreetMap's Nominatim, at no more than one request a second for the whole
deployment (shared through Redis), with a User-Agent that says how to reach us
(`ANNRAKSHAK_GEOCODER_CONTACT`), and the screen credits OpenStreetMap whenever
its data named the place (`app/geo.py`, `frontend/landing/src/lib/geocode.ts`).

What survives erasure is the disease, with nobody in it: a confirmed case of
bacterial blight in Bhandara in September is a fact about a district, not about
a person. The case keeps its crop, date and district; the farm loses its name,
its village and its precise location (rounded to about 11 km). That is the
anonymisation the DPDP Act contemplates, and it is why the surveillance map
does not develop holes when somebody leaves. The rules are in
`backend/app/erasure.py`, in one place, in words.

## Deploy it

One image serves the browser app and the API from the same origin — a
first-party session cookie, no CORS, and every farmer's photograph fetched with
the viewer's own session.

```bash
cp .env.example .env     # fill in its PRODUCTION section: SITE_ADDRESS, POSTGRES_PASSWORD,
                         # ANNRAKSHAK_PUBLIC_URL, Turnstile, VAPID_PRIVATE_KEY, SMTP
docker compose up -d --build
```

That is HTTPS in front (Caddy), the app and API, Postgres, Redis, and a nightly
backup. The trained model is mounted from `ml/artifacts/` rather than baked
in — without it the API still starts and serves the labelled stub, and
`/health` says so.

**HTTPS.** A phone opens its camera, keeps a Secure session cookie and accepts
notifications only from a secure page, so without HTTPS the scan, the live
field walk, sign-in and alerts stop at the first farmer. Point a DNS name at
the machine, open ports 80 and 443, and set `SITE_ADDRESS` to that name: Caddy
gets and renews the certificate itself (`deploy/Caddyfile`). It streams the
alert feed and the live walk's WebSocket rather than buffering them, and it is
the only way in: the API is not published on the host, which is what lets the
app believe the caller's address Caddy passes on (`ANNRAKSHAK_TRUST_PROXY=1`)
for its per-IP limits. `SITE_ADDRESS=localhost` tries the whole stack on a
laptop with a locally trusted certificate.

**Health and logs.** `/health` says the process is up and which model it
serves; `/ready` says the database answers too, and is what the container's
health check and any load balancer should ask. In production every log line
is one JSON object carrying the request it belongs to (the same id the caller
gets back in `X-Request-ID`, and Caddy's in its own line), with one line per
request giving its status and time. `/metrics` gives the numbers a pilot is
run from, in Prometheus's format: requests and their time by route, when the
watcher last finished a sweep, SMS, emails and notifications sent and failed,
and whether the photo model is the stub. In production a scraper presents
`ANNRAKSHAK_METRICS_TOKEN` and asks `api:8010` on the compose network; Caddy
refuses `/metrics` from the internet. Each container's log is capped at five
files of 10 MB, and each container has a ceiling on CPU and memory; the photo
model sizes its threads to the API's.

**What production refuses to do.** With `ANNRAKSHAK_ENV=production` the app
will not start while any of these is true (`config.start_checks`, one test
each). On a laptop the same list is printed as warnings and ignored.

| Setting | Why it stops a deploy |
| --- | --- |
| `ANNRAKSHAK_DEMO_LOGIN` on | anyone can sign in as a demo farmer or officer |
| `ANNRAKSHAK_EXPERT_AUTO_VERIFY` on | an officer verifies themselves, takes a supervisor's rank from their own sign-up form, and may read any farmer's case |
| `ANNRAKSHAK_COOKIE_SECURE` off | the session cookie travels over plain HTTP |
| `ANNRAKSHAK_DB_URL` on SQLite | one writer, so more than one worker corrupts or blocks |
| `ANNRAKSHAK_PUBLIC_URL` still localhost | links in emails and notifications reach nobody |
| `EMAIL_BACKEND=outbox` | sign-in codes are written to a file, not sent |
| `ANNRAKSHAK_AUTH` off | every farm, case and photograph is open to anyone without signing in |
| `ANNRAKSHAK_TRUST_PROXY` not set | every per-address limit would count the proxy, so one caller's sign-in codes use up everyone's; set it, to `0` if nothing stands in front |
| `TURNSTILE_SECRET` a Cloudflare test key | the box on sign-in is shown, answered and ticked, and refuses nobody |
| `SMS_BACKEND=outbox`, or msg91 without a DLT template | sign-in codes and alerts by SMS are written to a file, or dropped by the operator |

`SMS_BACKEND=off` does not stop a deploy — it is a choice — but the server says
at start-up what it costs: a farmer with no smartphone and no email gets no
warning, no expert answer and no follow-up question.

The last one is the quiet one, and the reason the list is worth reading
rather than trusting: every other failure here looks like a failure. A test
Turnstile key looks exactly like success — a real widget, a real round trip,
a real tick — while the answer was settled before the request arrived.

**Scaling past one container.** More API containers share the work, and three
things have to be shared with them:

- **Redis**, which production already refuses to start without. The watcher —
  weather rules, the risk sweep, push and email — runs in whichever container
  holds its lease there, so every farmer gets each alert once; if Redis stops
  answering, nobody sweeps until it is back, rather than everybody.
- **One `VAPID_PRIVATE_KEY`**, also required in production: a phone subscribed
  through one container must accept a notification signed by another.
- **The photographs** in `/data/uploads`. Containers on this machine mount the
  same `annrakshak-data` volume and share them already (`docker compose up
  --scale api=2`). Containers on other machines must mount the same shared
  storage there (NFS, or a managed file share); otherwise a photograph taken
  through one machine is a broken image, and a missing case file, on the
  other.

**When a new model ships.** Open cases carry the verdict of whatever model was
live when the photo arrived. Re-read them through the deployed one, once per
model, right after the new `ml/artifacts/` is in place and the API restarted:
a supervisor's workload panel says how many are waiting and re-reads them in
one press, or from the container
`docker compose exec api python -m app.redecide` (a dry run) and then
`... --apply` (`--demo yes` for the demo office). Only cases a model opened
are re-read; one a person opened (the farmer asking for an expert, a crop
that got worse, an alert check that found the pest, a live walk) is left
exactly as it is. Every photograph of a problem is read, not only the newest.
Nothing is closed and no farmer is told anything: photos none of which is a
crop say so to the officer, a case with any photo still needing an expert keeps
its place with a current reason, photos the model reads as different problems
say that, and a case whose every crop photo the model is now sure of, and sure
of the same thing, goes to the top of the queue with that answer already
chosen, for a one-press confirm. The farmer's own screens keep saying why
the case went to an expert in the words they were first shown. A case whose
photo is gone, or whose crop has no photo model, is left as it was decided and
marked as looked at, so the count comes down. One press reads up to 40 cases
and says how many are left.

**Upgrading a database from before India's clock.** Every time the app keeps
is now India's (`app/clock.py`). A server that ran in UTC, as the container
and Neon's own clock both do, stamped what it wrote before that release five
and a half hours behind, and those rows are now read on India's clock. Once,
at the upgrade: cases already open show waits five and a half hours too long,
and the first overdue sweep may pass some of them to the next officer early;
sign-ins and codes issued in the last hours end early, so those farmers sign
in again; older notices sort a little out of place among new ones. Nothing
is repaired afterwards because nothing can be: a row does not record which
clock wrote it, and a laptop in Pune wrote India's time all along. Upgrade at
a quiet hour, and tell the district offices the waits on that day's open
cases run long.

**The first supervisor.** Production never lets an officer's sign-up verify
itself, and only a verified supervisor covering a district can verify an
officer there, so a new database has nobody who can let the first officer in.
The person running the server appoints that one, from the server's shell, once
the officer has signed up from the login screen and their post has been checked:

```bash
docker compose exec -w /app/backend api python -m app.admin make-supervisor \
  --email dsao.bhandara@maha.gov.in                 # shows who and where; writes nothing
docker compose exec -w /app/backend api python -m app.admin make-supervisor \
  --email dsao.bhandara@maha.gov.in --apply         # appoints, and records it in the office's log
```

It works only for an officer's own account, never a demo one, and only for
districts that have no supervisor yet. After that, officers are verified by
their supervisor in the console, where the district office can see it.

**Backups and restoring.** The `backup` service saves the database
(`pg_dump`, with the same Postgres image the database runs) and the
photographs every night at `BACKUP_AT`, India time, and keeps `BACKUP_KEEP_DAYS`
nights (14 unless set). A photograph already saved the night before is linked,
not copied again, so a month of nights costs little more than one. A volume on
the same disk does not survive the disk: set `BACKUP_PATH` to storage that
leaves the machine. `docker compose ps` shows the service unhealthy when no
backup has succeeded for a day.

Erasure reaches the backups too, on a delay: a farmer who deletes their account
is left out of every later night, and is gone from the backups once the last
night that held them is pruned, `BACKUP_KEEP_DAYS` after they asked. Keep the
retention short, and say what it is in the privacy notice.

To restore, stop the app, put back a night, and start it again:

```bash
docker compose stop api
docker compose exec backup ls /backups/db /backups/photos      # pick a night
docker compose exec backup /bin/sh /backup.sh restore-db /backups/db/annrakshak-20261201-023000.dump
docker compose exec backup /bin/sh /backup.sh restore-photos 20261201
docker compose start api
```

`restore-db` replaces what the database holds with the dump; `restore-photos`
puts that night's photographs back and leaves newer ones alone. CI takes a
backup of a real database, loses it, and restores it this way on every change
to the kit, so these commands are known to work rather than hoped to.

**Behind a proxy.** `ANNRAKSHAK_TRUST_PROXY` is the number of proxies in front
that append to `X-Forwarded-For` (`1` for the usual TLS proxy, `0` for none;
production refuses to start until it is set, and `docker-compose.yml` sets it
to 1 for its own Caddy). The caller is read that many hops in from the right of
the header, because the left is whatever the caller typed. Left at 0 behind a
proxy, every request seems to come from the proxy and one caller's sign-in
codes use up everyone's. A proxy of your own must append to the header (nginx
`$proxy_add_x_forwarded_for`) or replace it, never pass it along untouched.

**Behind another proxy.** This compose file's own Caddy is the only proxy it
trusts. With a cloud load balancer in front of it, two settings in `.env`
change together:

- `SITE_TRUSTED_PROXIES`, the balancer's address ranges (for example
  `10.0.0.0/8`). Without it Caddy throws away the `X-Forwarded-For` the
  balancer sends and writes the address it saw, which is the balancer's, so
  every farmer shares one per-IP limit, the 20 sign-in codes in 15 minutes
  among them, and no setting in the app can get the farmer's address back.
- `ANNRAKSHAK_TRUST_PROXY=2`, one count for each proxy, once Caddy keeps the
  balancer's header.

Either one alone still counts every farmer as the balancer. Never set either where the API can be reached directly, or that header
is whatever the caller typed and every per-IP limit counts a fiction.

A loopback address, or a private one with no proxy declared, is never counted
as a caller (`limits.place`): it is the proxy's own. The laptop demo is the
case in point — tunnel, then Vite, then the API, so every visitor arrives as
`127.0.0.1`. Demo sign-ins then share one ceiling sized for a hall
(`DEMO_SIGNINS_UNPLACED`), and a wrong sign-in code is held against the
browser's cookie alone. To count visitors one by one there, the Vite proxy
already appends to `X-Forwarded-For`; set `ANNRAKSHAK_TRUST_PROXY=2` if the
tunnel appends too (see `scripts/com.annrakshak.tunnel.plist`).

## Data

ICAR crop disease & insect-pest images (rice, maize), a second wave of 10,174
de-duplicated cotton, soybean, maize and rice field photos, and further sources
folded in per crop (`data/ingest_*.py`); IMD rainfall (subdivision monthly
1901–2017, normals, monsoon departures); MoSPI ENVSTATS pesticide consumption;
ICAR technology repository (24 technologies, 7 institutes) linked to our pests;
262,778 Kisan Call Centre plant-protection calls (2010–2025);
live Open-Meteo weather; and INSAT-3DS Hydro-Estimator rainfall from MOSDAC.
Provenance, hashes and caveats are recorded per image in `data/DATASETS.md`, which
stays with the data rather than in the repository.

**Acknowledgement:** satellite rainfall data courtesy of MOSDAC (Meteorological
& Oceanographic Satellite Data Archival Centre), Space Applications Centre,
ISRO — https://mosdac.gov.in.
