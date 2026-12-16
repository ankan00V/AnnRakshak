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
| Multilingual advisories | Ten languages, following the farmer's saved choice: Marathi, Hindi, English (hand-authored) + Bengali, Tamil, Telugu, Kannada, Malayalam, Gujarati, Punjabi (machine translated once with AI4Bharat IndicTrans2 / Sarvam-Translate, placeholders checked, pending native review). The live call's camera guidance and its coaching hints are in the same ten, not English-for-seven. Voice in each: Bhashini (MeitY), Sarvam as fallback |
| Weather-based alerts in real time | Hour-by-hour weather and **15 weather→action rules** (lightning, heavy rain, gusts, frost, heat at flowering, fungal weather, spray window, irrigation by FAO-56 water balance…) — in the app instantly, as phone notifications and by email |
| Crop health from space | Satellite greenness (NDVI, Sentinel-2/Landsat 8) and soil moisture per field; a greenness drop becomes an alert, and a canopy collapse ends the season |
| Farmer demand signal | 262,778 Kisan Call Centre plant-protection calls from Maharashtra, 2010–2025 (cotton 182,376 · soybean 54,675 · maize 17,748 · rice 7,979), 135,342 of them matched to a pest group — when and where farmers actually ask about each one |
| IPM + safe input usage | Advice ladder is cultural → biological → chemical, enforced at load and at composition; veto-only spray check |
| Referral to extension / labs | Escalation queue with ETA, lab-referral flag, Kisan Call Centre one-tap call |
| Follow-up monitoring | Day-4 check-in, and the question is actually asked: on the day it falls due the farmer is reminded once, outside quiet hours, in the app and on their phone. "Got worse" re-escalates automatically — an answer that used to arrive only from whoever happened to open the app on the right day |
| Learns from field confirmations | Capped per-district prior + confirmed-vs-corrected field accuracy (not retraining — stated as such) |
| Dashboards for officials | `/officer`: seven tabs plus Darpan — Today, Queue, Map, Advisories, Inputs, Model & gaps, and Officers (supervisors only). KPIs, gate breakdown, risk outlook, district table, IMD rainfall vs normal, MoSPI pesticide baseline, input indent, model card |
| Linking a diagnosis to the wider world | 43 of 48 knowledge-base targets carry their **EPPO code** — the identifier that survives a scientific name changing, and what links a verdict to pesticide registrations. The five without one have no single organism to name |
| Help inside the app | **Krishi** for farmers (55 authored topics, 7 live answers from their own field, understands English/Hindi/Marathi/Hinglish, speaks and listens, never invents and never names a pesticide) and **Darpan** for officers (15 intents, answered only from the district's own rows) |
| Two roles, signed in | Farmers and experts sign up with different questions — a farmer's village, GPS field location, crop, sowing date, area, water source and Soil Health Card pH set up their advice; an expert's designation, organisation, staff ID, qualification, experience, districts, crops, specialities and languages decide which cases reach them, and their post decides their authority. One-time codes by email (hashed), HttpOnly sessions, every call checks who is asking (`app/auth.py`) |

## Principles that are enforced in code

- **Never a confident wrong answer.** One gate (`engine/gate.py`) returns exactly one of advise / clarify / escalate / retake. Tests cover every band.
- **Uncertainty is shown.** The farmer sees the confidence against the gate's own thresholds, and the alternatives.
- **Chemical last.** The knowledge base refuses to load a ladder that isn't cultural → biological → chemical.
- **Veto, never endorse.** The spray check has no vocabulary for "safe".
- **Every alert carries a task.** The database refuses an alert without inspection tasks.
- **Labelled stub.** Without a trained model the API says `is_stub: true` and the app shows a banner.
- **Your farm is yours.** A farmer sees only their own fields; an expert's verdict carries their signed-in name, not a typed one.
- **A checkpoint the database cannot record is refused at load**, rather than failing one farmer's photo at a time — a model's name and labels both grow as datasets are folded in, and that has cost a day of diagnoses before.
- **A place name from someone else's database is dropped if it does not fit**, not cut. Half a village's name is a different village.

## The model, measured

Everything in this section is written by `ml/evaluate.py --write` from
`ml/artifacts/meta.json` — the same record the officer's model card reads — so
the two cannot disagree. The full training report (`ml/reports/MODEL_REPORT.md`)
is kept on the machine that made it, like every other `.md` outside this file.

<!-- model-measured:start (written by ml/evaluate.py --write; edit that, not this) -->
Deployed: `icar+extra+more+paddy+asdid+local+cotton+thin+wave3-efficientnet_v2_s-warmstart-20261117` (trained 2026-11-17), **46 classes over 45 advisory targets across all four crops**. Measured 2026-12-16 by `ml/evaluate.py`: the app's own decision — photo checks, then the gate — replayed on test photos that no training step, confidence bar or photo check ever used (bars and checks are fitted on the validation photos). 95% intervals in brackets.

| Test photos | n | Top-1 | Answered directly | Right when answered |
|---|---|---|---|---|
| rice | 2,753 | 82.8% | 54.8% | **95.6%** (94.5–96.5) of 1,509 |
| maize | 1,017 | 96.3% | 87.9% | **98.4%** (97.4–99.1) of 894 |
| cotton | 891 | 96.7% | 88.8% | **98.4%** (97.2–99.0) of 791 |
| soybean | 2,048 | 93.7% | 87.4% | **97.8%** (97.0–98.4) of 1,790 |
| **all four crops** | 6,709 | 90.0% | 74.3% | **97.3%** (96.9–97.7) of 4,984 |
| ICAR field photos alone (rice, maize) | 126 | 88.9% | 46.8% | **96.6%** (88.5–99.1) of 59 |

None of these test photos is yet a farmer's own phone in their own field: every row is a public dataset. As experts confirm cases, `ml/export_confirmed.py` exports them and the next training run keeps one farm in three out of training as that test (`ml/splits.py`), and it is added here as its own row.

Photos that are **none of our crops** (beans, weeds, PlantVillage's other crops; the half the other-plant check was not built from): advice on **3 of 295** (1.0%), down from 73 of 295 before the check; 290 were sent back for a photo of the farmer's own crop.
A kind of plant the check has never seen does worse — advice on beans 40 of 200, plantvillage 25 of 200, weeds 36 of 200 with that set left out of its bank — so the bank should grow with every expert-confirmed "something else".

Blurred photos are sent back for a retake instead of read: of test photos blurred by 4 px, 84% are; by 6 px, 100%. Lightly blurred (2 px) photos that get through are answered right 96.5% of the time.

**End to end, as a farmer uses it** (`ml/live_eval.py`, 2026-12-16, this model): 2,488 test photos posted to the real diagnose endpoint were answered directly 68% of the time and right **96.5%** (95.5–97.3) of those, with 132 asked a field question, 459 sent to an expert and 195 asked for a retake. One full live video-call walk per class, 47 walks: **46 right** (3 of them also reported a second problem as seen), 1 cautious, 0 missed, 0 wrong.

**Still learning** — fewer than 30 test photos, so never advised on their own (the farmer is asked one field question, or an expert looks): cotton alternaria leaf spot (28), maize aphid (7), maize curvularia leaf spot (7), maize downy mildew (8), maize maydis leaf blight (23), rice false smut (22), rice skipper (7), rice white stem borer (7).

**Answered on their own, but right less than 95% of the time on the test photos** (each bar was chosen on validation photos; the pooled figure above hides these): maize ear rot (36 of 38), maize turcicum leaf blight (52 of 55), rice bacterial panicle blight (47 of 53), rice downy mildew (57 of 62), rice sheath blight (61 of 71), rice tungro (312 of 330), soybean septoria brown spot (21 of 23).

**Read the extra-source rows with care.** This model's test split was cut photo by photo, before near-duplicates were grouped: 1,656 of its 6,583 extra test photos (25%) have a training photo within 8 bits of dHash — extra 53%, dhan 40%, mendeley2 32%, paddy 30%. The next training run splits by near-duplicate group (`ml/splits.py`) and keeps every group holding a photo this model trained on in training, so its test photos are unseen by both models and both are scored on them; `ml/train.py --hold-out-source`, from ImageNet weights only, measures a whole source it never trained on.

On the 126 ICAR photos: macro-F1 0.69, calibration error 0.115 → 0.062 after temperature scaling.

This model went live after 2 recorded deploy check(s), all passed. Every retrain from here is compared with it on every class, every crop and blurred photos (`ml/deploy_checks.py`), and is refused if any is worse beyond what the photo counts explain, or if it advises on more than 5% of the other-plant photos.

An earlier comparison of approaches, on ICAR photos only, from the two-crop model this one was grown from — kept for the method, not as this model's score:

| Method | Test accuracy | Macro-F1 |
|---|---|---|
| densenet201 + ANN (frozen) | 81.8% | 0.818 |
| efficientnet v2 s + ANN (frozen) | 82.5% | 0.823 |
| mobilenet v3 large + ANN (frozen) | 79.4% | 0.791 |
| efficientnet v2 s fine-tuned | 89.7% | 0.895 |
<!-- model-measured:end -->

**How the bars were set, and why the numbers are honest.** `ml/tune_gate.py`
chooses each class's confidence bar (`config.TARGET_GATE`) on the validation
photos only, as the lowest bar reaching 0.95 precision; `ml/fit_photo_checks.py`
fits the familiarity, other-plant, blur and hue checks on the same validation
photos. The table above is measured on the test photos, which none of those
choices saw. The bars used to be chosen on the test photos and reported on
them too, which flattered every figure. Field accuracy is tracked separately,
from expert verdicts.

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
ml/                 train.py, then for a deployed model: build_familiarity.py, scan.py,
                    fit_photo_checks.py, tune_gate.py, evaluate.py (the numbers above),
                    model_release.py (the checksummed weights; model_release.json pins
                    them), deploy_checks.py, splits.py, composite.py, reports/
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
# The deployed weights and photo checks, checked byte for byte against ml/model_release.json.
# fetch downloads them once the archive has been published (model_release.py pack --url); until
# then give it the archive packed on another machine or checkout: fetch --url <path to its .tar>
.venv/bin/python ml/model_release.py fetch && .venv/bin/python ml/model_release.py verify
# Or train your own (hours on an M-series Mac; see ml/train.py --help for the source flags), then
# deploy the candidate per crop, which also builds the photo checks the server will not answer without:
#   .venv/bin/python ml/train.py --with-extra --with-more ...
#   .venv/bin/python ml/deploy_candidate.py --crops rice,maize,cotton,soybean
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
  carrying the app's stamp: the account, the profile, every field, every
  problem, every photograph, every alert and every email we sent. It is a
  document rather than a data dump because the person who asked is the person
  who has to be able to read it, and a farmer handed a `.json` file has been
  answered without being told. Devanagari and the other six Indic scripts are
  shaped with HarfBuzz and drawn from fonts that ship with the app, since a
  container has none and the farmer's own language rendering as broken pieces
  would be worse than English (`app/report.py`).
- **Delete my account** — the person is erased. Name, phone, email, village,
  the fields' coordinates, the sessions, the push subscriptions, the record of
  our emails, and every photograph, as files on disk and not only rows.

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
cp .env.example .env     # ANNRAKSHAK_PUBLIC_URL, SMTP, GROQ_API_KEY, POSTGRES_PASSWORD
docker compose up --build
```

That is the API, Postgres and Redis. The trained model is mounted from
`ml/artifacts/` rather than baked in — without it the API still starts and
serves the labelled stub, and `/health` says so.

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
| `TURNSTILE_SECRET` a Cloudflare test key | the box on sign-in is shown, answered and ticked, and refuses nobody |

The last one is the quiet one, and the reason the list is worth reading
rather than trusting: every other failure here looks like a failure. A test
Turnstile key looks exactly like success — a real widget, a real round trip,
a real tick — while the answer was settled before the request arrived.

**Scaling past one container.** The background watcher — weather rules, the risk
sweep, push and email — must run in exactly one process, or every farmer gets
each alert twice. Run more API containers with `ANNRAKSHAK_WATCH=off` and leave
it on in one. Redis carries the live updates between them, so an alert raised in
one container reaches a tab held open by another.

**When a new model ships.** Open cases carry the verdict of whatever model was
live when the photo arrived. `python -m app.redecide` re-reads them through the
deployed one — a photo that is not a crop withdraws its case, one still needing
an expert keeps its place with a current reason, and a model that is now
confident changes nothing by itself. Dry run unless asked otherwise.

**Behind a proxy.** Set `ANNRAKSHAK_TRUST_PROXY=on` only when something in front
really does set `X-Forwarded-For`; otherwise that header is whatever the caller
typed and every per-IP limit counts a fiction.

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
