# AnnRakshak

**Created and developed by Ankan Ghosh**

© 2026 Ankan Ghosh. All rights reserved.

This repository is published for portfolio review, educational
evaluation, and technical demonstration.

Viewing this project does not grant permission to:
- Claim this project or its implementation as your own.
- Reproduce or redistribute its source code without permission.
- Use substantial portions of the implementation in another
  project without authorization.

Original authorship and development history are documented
through this repository's Git commit history.

For permissions, contact the author.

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
| `/app` | Farmer | A PWA with ten languages in the menu: diagnose from a photo, walk the field on a live call, hourly weather and spray windows, alerts with tasks, history, their own record to correct. **Krishi** sits in the corner: 55 help topics, seven answers read from their own field, and pest and crop questions answered from the advisories. |
| `/officer` | KVK scientist, agriculture officer, agronomist | One console for the district: today's work, the case queue (review a bundle, confirm / correct / refer to a lab), a hotspot map, advisories to issue, the input indent, model gaps, staff, their own record. **Darpan** answers 16 kinds of question about the district from its own rows — never from the model's imagination. |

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
| Image-based symptom identification | `ml/train.py` → EfficientNetV2-S, **46 classes: 41 diseases, pests and disorders, and the healthy plant, of rice, maize, cotton and soybean**; `/api/farms/{id}/diagnose` |
| Real-time field scouting | **Live field check** (`/app/live`), one route per device. On a phone, a video call with the AI over a WebSocket: it tells the farmer where to point the camera (field, plant, leaf top and underside, base, a second spot) and coaches bad frames — spoken, in all ten languages. On a laptop, where there is no camera to carry down a row, the same engine reads an uploaded clip instead: frames straight through, no steps indoors that nobody can follow, and when a clip yields nothing it names the wall it hit (not a crop, one spot only, too dark, blurry, too far) rather than reporting a clean field. Either way it reports only problems seen in two or more separate close-ups — a video gets no easier bar than a walk — and the result keeps how the looking went: a timeline of the video with the seconds each problem was seen at, how many frames were readable, which views a walk skipped, and a plain sentence when the footage was a different crop from the field's. A dropped line does not cost the walk or the read: the session is held, the phone or the browser dials back in and carries on, and an answer lost on its way back is given again rather than saved twice. On a slow link the phone sends smaller frames (measured: 40% fewer bytes, same answer on 158 of 160 photos). The result also carries weather now, soil pH (sensor → Soil Health Card → SoilGrids), modelled soil moisture, and forecast risks. Nothing is recorded except evidence photos of a problem. |
| Pest-trap or sensor inputs | Trap counts vs ICAR-CICR action levels; field-sensor readings override the district forecast for that farm and day. A trap counter or probe posts unattended with its own per-farm token — revocable, write-only, rate-limited per device (`POST /api/device/traps`, `/api/device/sensor`; `docs/INTEGRATIONS.md`) — and `scripts/simulate_device.py` is a device that speaks it. Leaf wetness, the one reading no forecast carries, raises a disease alert a level where a rule names a sourced infection period |
| Weather-based risk forecasting | `engine/risk.py` — the Open-Meteo window (past rain replaced by what INSAT-3DS measured, where MOSDAC is connected; any day replaced by the field's own sensor), the crop's stage, this season's own history of the problem, trap counts and leaf wetness. A satellite greenness drop raises a level. The month's rain against the IMD normal (1901–2015) is shown alongside, on the farmer's weather screen, and Darpan quotes the normal; neither enters the score |
| When the crop will actually be ready | `engine/phenology.py` — growing-degree-days from this field's own temperatures, not a flat "rice is 160 days". Observed (the satellite saw the canopy go) beats thermal beats calendar, and a thermal guess is clamped to the crop calendar's range |
| Geospatial hotspot mapping | Officials' map: confirmed / awaiting-expert / AI-advised cases, 5 km spread radius, active risk alerts |
| Expert validation | `/officer/queue`: pre-packed case bundles with Grad-CAM and the farm's history, confirm / correct / refer to a lab, a three-minute timer. Cases route by district, speciality and current load, and the farmer is told what the expert said — in the app the same second and as a phone notification, in their own language, whatever the hour — instead of having to reopen the app and find History themselves |
| Multilingual advisories | Ten languages, following the farmer's saved choice: Marathi, Hindi, English (hand-authored) + Bengali, Tamil, Telugu, Kannada, Malayalam, Gujarati, Punjabi (machine translated once with AI4Bharat IndicTrans2 / Sarvam-Translate, placeholders checked, pending native review). The spray check's warnings are never machine translated into the seven: there they show in English, labelled as such, until a named native speaker approves each line (`review_translations.py --import --reviewer NAME --native-speaker-approved`); an AI's check of a back-translation, or a sheet imported under a translation engine's name, unlocks nothing. The live call's camera guidance and its coaching hints are in the same ten, not English-for-seven. Voice in each: Bhashini (MeitY), Sarvam as fallback |
| Weather-based alerts in real time | Hour-by-hour weather and **15 weather→action rules** (lightning, heavy rain, gusts, frost, heat at flowering, fungal weather, spray window, irrigation by FAO-56 water balance — a rainfed field is never told to irrigate…) — in the app instantly, as phone notifications, by email, and **by SMS for a basic phone**. An outbreak an expert confirms nearby and an officer's advisory go out the moment they are made, not at the next half-hourly sweep |
| Crop health from space | Satellite greenness (NDVI, Sentinel-2/Landsat 8) and soil moisture per field; a greenness drop becomes an alert, and a canopy collapse ends the season |
| Farmer demand signal | 262,778 Kisan Call Centre plant-protection calls from Maharashtra, 2010–2025 (cotton 182,376 · soybean 54,675 · maize 17,748 · rice 7,979), 135,192 of them matched to a pest group — when and where farmers actually ask about each one |
| IPM + safe input usage | Advice ladder is cultural → biological → chemical, enforced at load and at composition; veto-only spray check |
| Referral to extension / labs | Escalation queue with the time an officer must answer by (the farmer is told "by 6 pm today", never a made-up number of minutes) and the Kisan Call Centre one tap away. The officer is emailed and pushed when a case lands on their desk, warned an hour before it moves on, and the clock runs in working hours only. A sample is referred to a **named plant clinic** from a 40-entry directory of Maharashtra KVKs, state agricultural universities and ICAR-CICR (each entry sourced; no invented telephone numbers). The case waits in `pending_lab` rather than closing, the farmer gets the address and the sampling steps in their language, and the officer records the result — which amends the verdict, the advice and the district's counts when the clinic disagrees |
| Follow-up monitoring | Day-4 check-in, and the question is actually asked: on the day it falls due the farmer is reminded once, outside quiet hours, in the app, on their phone and by SMS (reply 1, 2 or 3). "Got worse", or "the same" twice in a row, re-escalates automatically. Officers see better / same / worse by problem, and the fields that never answered, on Today and from Darpan |
| Learns from field confirmations | Two loops, kept apart. At once: a capped per-district prior and a record of where experts confirmed or corrected the model, by problem. For the next model: `ml/export_confirmed.py` exports every expert-labelled photo from a real field (never the demo's, never a repeat, never a test photo), `ml/train.py --with-confirmed` trains on them with one farm in three kept out as the field test, and the result goes live only if it is no worse on every class. Nothing retrains by itself; Model & gaps shows how many labelled field photos are waiting |
| Dashboards for officials | `/officer`: seven tabs plus Darpan — Today, Queue, Map, Advisories, Inputs, Model & gaps, and Officers (supervisors only). KPIs, gate breakdown, risk outlook, district table, MoSPI pesticide baseline, input indent, model card |
| Linking a diagnosis to the wider world | 50 of 55 knowledge-base targets carry their **EPPO code** — the identifier that survives a scientific name changing, and what links a verdict to pesticide registrations. The five without one have no single organism to name |
| Reaching farmers without a smartphone | **SMS** (`app/sms.py`): sign-in codes, weather warnings, high-risk and outbreak alerts, the expert's answer with its first step (a short form written for each problem in `kb/advisories.json`, so it fits the DLT template's slot on MSG91 too) and the Kisan Call Centre number, and the day-4 question — answered by texting back 1, 2 or 3 (`/api/sms/inbound`). Built and tested; MSG91 sending needs the DLT templates in `sms.DLT` registered. For a demo, `SMS_BACKEND=outbox` writes each message on the server and the officer's Today page shows every text in and out |
| Help inside the app | **Krishi** for farmers (55 authored topics, 7 answers read from their own field, pest and disease questions answered from the advisories; reads and answers eleven languages, the ten in the menu and typed Odia, in their own script or, for Hindi and Marathi, in English letters; speaks and listens in the ten) and **Darpan** for officers (16 kinds of question, answered only from the district's own rows). Both work with no language model at all. With one (Groq), it reads messy questions and phrases the app's own lookups — **grounded generation**: an answer naming a number, an amount (checked with its unit: "2 g" is not the field's "2 acres"), a pesticide (any ingredient India's register, consumption returns or banned list records, DDT included, in Latin letters or in Devanagari) or one of the trade names the Kisan Call Centre's answers use, or a pest or disease that no lookup returned is thrown away for the fixed answer; a chemical comes only from the advisory's CIB&RC-checked ladder, last; and the farmer's name, phone, email and village never leave the server: everything the model is sent, the question as typed included, carries a marker in their place (Darpan's, every name and village in the records, and in the officer's question a misspelt one or a first name alone too), and the server writes them back after the check |
| Two roles, signed in | Farmers and experts sign up with different questions — a farmer's village, GPS field location, crop, sowing date, area, water source and Soil Health Card pH set up their advice; an expert's designation, organisation, staff ID, qualification, experience, districts, crops, specialities and languages decide which cases reach them, and their post decides their authority. One-time codes by email (hashed), HttpOnly sessions, every call checks who is asking (`app/auth.py`) |

## Principles that are enforced in code

- **Never a confident wrong answer.** One gate (`engine/gate.py`) returns exactly one of advise / clarify / escalate / retake. Tests cover every band.
- **Uncertainty is shown.** The farmer sees the confidence against the gate's own thresholds, and the alternatives.
- **Chemical last.** The knowledge base refuses to load a ladder that isn't cultural → biological → chemical.
- **Veto, never endorse.** The spray check has no vocabulary for "safe".
- **A model phrases, the app decides.** Krishi's and Darpan's model-written answers are checked in code before anyone reads them (`app/grounding.py`): every number, amount (number and unit together), pesticide or trade name (in Latin letters or Devanagari) and pest or disease name must come from the app's own lookups — the farmer's question is not evidence. A trade name that is also an everyday word ("Saaf" is clean, "Tilt", "Score") counts where a product stands: after "spray" or "use", or before an amount. A trade name the KCC answers never use rests on the model's instructions alone. A description of symptoms never gets one name back: two or more candidates, or a photo.
- **Every alert carries a task.** The database refuses an alert without inspection tasks.
- **Labelled stub.** Without a trained model the API says `is_stub: true` and the app shows a banner.
- **Your farm is yours.** A farmer sees only their own fields; an expert's verdict carries their signed-in name, not a typed one.
- **A checkpoint the database cannot record is refused at load**, rather than failing one farmer's photo at a time — a model's name and labels both grow as datasets are folded in, and that has cost a day of diagnoses before.
- **A place name from someone else's database is dropped if it does not fit**, not cut. Half a village's name is a different village.

## The model, measured

Everything in this section is written by `ml/evaluate.py --write` from
`ml/artifacts/meta.json`, the same record the officer's model card reads. That
file travels with the weights, so its published part is committed beside the
code as [`ml/measured.json`](ml/measured.json): every count behind every figure
here, class by class. A test rebuilds this section from it
(`backend/tests/test_docs.py`), so neither can change alone.

<!-- model-measured:start (written by ml/evaluate.py --write; edit that, not this) -->
Deployed: `icar+extra+more+paddy+asdid+local+cotton+thin+wave3-efficientnet_v2_s-warmstart-20261117` (trained 2026-11-17), **46 classes: 41 diseases, pests and disorders, and the healthy plant of 4 crops**. Measured 2026-12-24 by `ml/evaluate.py`: the app's own decision — photo checks, then the gate — replayed on test photos that no training step, confidence bar or photo check ever used (bars and checks are fitted on the validation photos). 95% intervals in brackets.

| Test photos | n | Top-1 | Answered directly | Right when answered |
|---|---|---|---|---|
| rice | 2,753 | 82.8% | 51.9% | **95.7%** (94.5–96.7) of 1,428 |
| maize | 1,017 | 96.3% | 86.6% | **98.5%** (97.5–99.1) of 881 |
| cotton | 891 | 96.7% | 87.2% | **98.6%** (97.5–99.2) of 777 |
| soybean | 2,048 | 93.7% | 86.1% | **98.3%** (97.6–98.8) of 1,763 |
| **all four crops** | 6,709 | 90.0% | 72.3% | **97.6%** (97.2–98.0) of 4,849 |
| without the photos that have a near copy in training | 5,053 | 91.0% | 75.2% | **97.6%** (97.1–98.0) of 3,798 |
| ICAR field photos alone (rice, maize) | 126 | 88.9% | 45.2% | **98.2%** (90.7–99.7) of 57 |

None of these test photos is yet a farmer's own phone in their own field: every row is a public dataset. As experts confirm cases, `ml/export_confirmed.py` exports them and the next training run keeps one farm in three out of training as that test (`ml/splits.py`), and it is added here as its own row.

Photos that are **none of our crops** (beans, weeds, PlantVillage's other crops; the half the other-plant check was not built from): advice on **3 of 295** (1.0%), down from 73 of 295 before the check; 290 were sent back for a photo of the farmer's own crop.
A kind of plant the check has never seen does worse — advice on beans 40 of 200, plantvillage 25 of 200, weeds 36 of 200 with that set left out of its bank — so the bank should grow with every expert-confirmed "something else".

Blurred photos are sent back for a retake instead of read: of test photos blurred by 4 px, 84% are; by 6 px, 100%. Lightly blurred (2 px) photos that get through are answered right 96.7% of the time.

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
photos. "Healthy" has a bar of its own (`config.HEALTHY_GATE`, 0.92), set by the
sick plants it would let through rather than by its precision: on the test
photos 27 sick plants were called healthy at the general bar and 9 are at this
one, for 117 of 962 healthy plants sent to an expert instead. The table above is
measured on the test photos, which none of those choices saw. The bars used to be chosen on the test photos and reported on
them too, which flattered every figure. Field accuracy is tracked separately,
from expert verdicts.

## What is real, and what is next

Built and tested is not the same as proved in a field. What stands today, and
what each part still needs from people outside this repository:

| | Today | Next |
|---|---|---|
| **Accuracy in farmers' fields** | Not measured. The figures above are held-out photos from published datasets. The verdicts in the demo district were written for the demo and are never counted or trained on | A season with one KVK: farmers' own photos, the scientist's verdict on each. The officer's screens already collect both, and Model & gaps reports the agreement |
| **Languages** | English, Hindi and Marathi written by hand. The other seven are machine translated and no line has been checked by a native speaker; until one is, spray warnings show in English there | One native reader per language, working from the sheet `backend/review_translations.py` prints |
| **SMS** | Both directions built and tested, sent to a file (`SMS_BACKEND=outbox`) | An MSG91 account and the sender's DLT templates, which only a registered organisation can file |
| **Traps and sensors** | The device API is live and `scripts/simulate_device.py` speaks it. No physical device has been connected | One trap counter and one leaf-wetness probe in a pilot field |
| **Odia** | The screens are translated but kept out of the menu: there is no voice for it here, and a farmer who cannot read needs one | A voice, then the menu |
| **Scale** | A weather and risk sweep over 500 fields takes 13 s when every field is new and 5 s after that, on a laptop with SQLite and the forecasts already fetched. The sweep runs every half hour | A timed run on Postgres with a district's fields; a paid forecast plan, since the free one is rate limited |
| **Hosting** | Deploys with one `docker compose` file. The public link in use is a laptop behind a tunnel, for demonstrations | A server and a domain |
| **Rare problems** | Eight classes have fewer than 30 test photos. They are never advised on alone: the farmer is asked a question or an expert looks | More field photos of those eight |

## Layout

```
backend/            FastAPI app (port 8010)
  app/routers/      auth, farmer, expert, officials, krishi, darpan, live, weather, geo,
                    device (traps and probes), sms (replies by text), client_errors
  app/engine/       gate, doubt doctor, advisory, risk, phenology, weather, agromet,
                    satellite, livescan, assign, prior, vision, model, label check
  app/              the farmer's side: services, krishi, cropqa (pest questions), report (the
                    PDF of their data), erasure (the other half of consent)
                    the office's: office, desk, darpan, redecide (re-read the queue when a
                    model ships), admin (the first supervisor)
                    the language model and its fence: assistant, llm, grounding
                    languages and voice: i18n, voice, bhashini
                    reaching people: watch, notify, mailer, sms
                    the outside world: mosdac, geo, turnstile, devices
                    running it: config, clock, limits, bodylimit, headers, logs, metrics
  kb/               55 targets (50 with EPPO codes), 55 advisories, 26 cues,
                    61 pesticides, 56 registered products (CIB&RC), risk and weather rules,
                    40 plant clinics, home-made preparations, IMD rainfall normals, MoSPI
                    and DPPQS pesticide use, ICAR technologies, KCC signals, Krishi's
                    topics, the glossary and the translation memory (i18n/)
  tests/            the guarantees above, one file per area
  seed.py           demo fields and officer, and the presenter accounts
  demo_story.py     plays a history through the real API on held-out ICAR photos
frontend/landing/   React 19 + Vite: landing (/), farmer PWA (/app), district office and case
                    queue (/officer); its own README is the map
ml/                 train.py, then for a deployed model: build_familiarity.py, scan.py,
                    fit_photo_checks.py, tune_gate.py, evaluate.py (the numbers above, in
                    measured.json), live_eval.py (end to end), model_release.py (the
                    checksummed weights; model_release.json pins them), deploy_checks.py,
                    splits.py, composite.py, export_confirmed.py (experts' labels)
data/               ingest_*.py and fetchers per source; DATASETS.md records where every
                    photo and table came from (the raw data itself is gitignored)
deploy/             Caddyfile and backup.sh, used by docker-compose.yml
scripts/            docs_stats.py (the counts in this file, from the code), simulate_device.py
                    (a trap counter or probe), image_smoke.py (CI's check of the image)
docs/               INTEGRATIONS.md: the device and lab-referral contract, and every outside
                    service. The demo script and the semester report stay on the machine that
                    made them (.gitignore)
```

## Run it

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r ml/requirements.txt   # API + training/ingest deps (API alone: backend/requirements.txt)
cp .env.example .env              # add SARVAM_API_KEY for voice
.venv/bin/python data/ingest.py   # needs the datasets in data/raw — see data/DATASETS.md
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

**Giving a demonstration.** "Try the demo" is read-only: four shared fields that
every visitor is handed, where a sample photo opens as an unsaved example and
Krishi and Darpan send the visitor to register. Do not present from it. A live
demonstration is given from presenter accounts instead — ordinary, verified
accounts (one farmer per crop, a supervisor officer for their districts, and an ordinary officer
beside them, to show what a post does not allow)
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

Tests: `cd backend && ../.venv/bin/python -m pytest -q` and
`cd frontend/landing && npx vitest run`. On 25 December 2026 that was
2,527 backend tests passing on a laptop, with 25 skipped, and 452 in the
frontend. Each skipped one says why: 19 need Postgres or a Redis (CI has both),
two the trained weights, two raw source files that are not in the repository,
and two have nothing to check in today's knowledge base. The suites run on the
deterministic stub and never call a paid or outside service.

The numbers in this file are counted, not remembered:
`.venv/bin/python scripts/docs_stats.py --check` prints them from the code, the
knowledge base and `ml/measured.json` and names any sentence that says
otherwise (`--tests` adds both suites' counts), and `backend/tests/test_docs.py`
fails the build on one.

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
in — without it production refuses to start, unless `ANNRAKSHAK_VISION=stub`
asks for the labelled stub on purpose, and then `/health` says so.

**HTTPS.** A phone opens its camera, keeps a Secure session cookie and accepts
notifications only from a secure page, so without HTTPS the scan, the live
field walk, sign-in and alerts stop at the first farmer. Point a DNS name at
the machine, open ports 80 and 443, and set `SITE_ADDRESS` to that name: Caddy
gets and renews the certificate itself (`deploy/Caddyfile`). It streams the
alert feed and the live walk's WebSocket rather than buffering them, and it is
the only way in: the API is not published on the host, which is what lets the
app believe the caller's address Caddy passes on (`ANNRAKSHAK_TRUST_PROXY=1`)
for its per-IP limits. A photograph has ten minutes to arrive and anything else
two, then the sender is let go; the alert feed and the live walk have no such
clock. `SITE_ADDRESS=localhost` tries the whole stack on a
laptop with a locally trusted certificate.

**Health and logs.** `/health` says the process is up and which model it
serves; `/ready` says the database answers too, and is what the container's
health check and any load balancer should ask. In production every log line
is one JSON object carrying the request it belongs to (the same id the caller
gets back in `X-Request-ID`), with one line per request giving its status and
time. No line keeps a query string or the SMS callback's secret, and Caddy
keeps no access log at all, because its own would hold both. `/metrics` gives the numbers a pilot is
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

The Turnstile row is the quiet one, and the reason the list is worth reading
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
Nobody adds a district to their own record, a supervisor included: an officer who
takes on another one is added to it, by sign-in email, by the supervisor who
covers it (Officers).

**Backups and restoring.** The `backup` service saves the database
(`pg_dump`, with the same Postgres image the database runs) and the
photographs every night at `BACKUP_AT`, India time, and keeps `BACKUP_KEEP_DAYS`
nights (14 unless set). A photograph already saved the night before is linked,
not copied again, so a month of nights costs little more than one. A volume on
the same disk does not survive the disk: set `BACKUP_PATH` to storage that
leaves the machine. The dumps and photographs can be read only by the account
that wrote them (root, in the container), so whatever copies them elsewhere has
to run as root too. `docker compose ps` shows the service unhealthy when no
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
CIB&RC's register of pesticide uses; DPPQS consumption by pesticide;
ICAR technology repository (24 technologies, 7 institutes) linked to our pests;
262,778 Kisan Call Centre plant-protection calls (2010–2025);
live Open-Meteo weather; and INSAT-3DS Hydro-Estimator rainfall from MOSDAC.
Where each came from, its hash and what it cannot be used for are in
[`data/DATASETS.md`](data/DATASETS.md); the raw files themselves stay out of the
repository.

**Acknowledgement:** satellite rainfall data courtesy of MOSDAC (Meteorological
& Oceanographic Satellite Data Archival Centre), Space Applications Centre,
ISRO — https://mosdac.gov.in.
