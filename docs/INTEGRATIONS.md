# Integrations

Two things in this app come from outside a browser: a device in a field that
counts moths or measures the canopy, and a plant clinic that reads a sample.
Sections 1 and 2 are the contract for them. Section 3 lists every outside
service the server itself calls: what for, what it is sent, and what happens
when it does not answer.

Everything here is live code. Where a thing is not built, this file says so
rather than describing it in the present tense.

---

## 1. Devices: traps and sensors that post by themselves

`POST /api/device/*` (`backend/app/routers/device.py`)

### Why a device does not sign in

The rest of the app is a browser holding a session cookie. A probe on a solar
panel in a soybean field is not a browser: there is no one-time code for it to
read off a phone, a session lasts 24 hours, and one account holds one live
session — so a device that signed in as the farmer each morning would log the
farmer's own phone out each morning.

So a device gets its own credential. It belongs to one field, not to a person.
It does not expire on a clock. It can write readings and nothing else: with a
device token you cannot read the farmer's name, their photographs or their
cases, and you cannot write to any field but the one the token was made for —
there is no farm id in any request body, because the credential *is* the field.

### Making one

Signed in as the farmer who owns the field, or as the officer whose work it is
(the officer is often the one who hangs the trap): the field has an open case on
their desk, or they supervise its district. Being able to read a case nobody has
taken yet is not enough.

```http
POST /api/farms/{farm_id}/devices
{"label": "Pheromone trap, north corner", "kind": "both"}
```

`kind` is `trap`, `sensor` or `both`, and it is a permission, not a label: a
trap counter cannot write weather and a probe cannot write moth counts.

The answer carries the token **once**:

```json
{"id": 3, "label": "Pheromone trap, north corner", "kind": "both",
 "token": "ark_8Kd...", "token_prefix": "ark_8Kd0Qa", "readings": 0,
 "last_seen_at": null, "revoked": false}
```

Only `sha256(token)` is stored, as for a sign-in session. The token cannot be
recovered — a lost one is revoked and replaced, which is also what you want
when a trap counter is carried off out of a field.

| | |
|---|---|
| `GET /api/farms/{id}/devices` | what is posting to this field, and what has gone quiet (`quiet`: nothing for 48 hours, `DEVICE_QUIET_HOURS`) |
| `POST /api/farms/{id}/devices/{device_id}/revoke` | stop it. Readings it already wrote stay: they are the field's record, not the device's |

A farmer's key lasts until the farmer stops it. An officer's stops on its own
when the case is closed or moves to another desk, or when their badge or the
district is taken back; the next post answers `401`. For a trap that stays in
the field, the farmer adds it in their own app. The farmer sees who added each
device and may stop any of them; an officer may stop only their own. Every key
an officer makes, and its end, is a line in the office's record.

The shared demo fields take no devices: they belong to nobody and change for
nobody.

### Posting

Authenticate with a bearer header. Never a query string — a token there is
written into every access log and proxy cache between the field and here.

```http
GET /api/device/hello
Authorization: Bearer ark_...
```
→ which field this is, which crop, and what this credential may write. The
first call to make after flashing a token, and the way to check a token is
still live without writing anything.

```http
POST /api/device/sensor
Authorization: Bearer ark_...
Content-Type: application/json

{"readings": [
  {"on": "2026-07-14", "rh_max": 96, "t_min": 23.4, "t_max": 29.1,
   "rain_mm": 11.5, "leaf_wetness_h": 13, "soil_moisture_pct": 34}
]}
```

- One row per day per field; a day sent again updates it. Only the fields a
  reading carries are written, so a probe that reports soil pH alone does not
  wipe that day's weather with nulls.
- A day in the future is refused, and the whole post with it: a sensor day
  replaces the forecast, so a probe with a wrong clock would overwrite next
  week's weather. "Today" is India's date (`clock.today`), whatever
  zone the server runs in: at three in the morning in Maharashtra a UTC server
  is still on yesterday, and would refuse a device whose clock is right.
- Up to 31 days in one request (`MAX_SENSOR_DAYS_PER_POST`), so a device that
  lost signal for a month catches up in one post. The whole batch is written
  with one SELECT.
- `GET /api/device/readings` returns the last fortnight the server already
  holds, so a device can send only what is missing after an outage.

```http
POST /api/device/traps
{"target": "cotton_pink_bollworm", "count": 48, "traps": 2, "nights": 3,
 "trap_type": "pheromone", "recorded_on": "2026-07-14"}
```

The answer says what the count *did* — `fired` and `alerts_issued` — because a
device with an LED is worth telling, and because whoever is testing one needs
to see it. On a field with no crop standing the count is kept, nothing is
scored, and `why` says so; otherwise `why` is null. `target` must be a pest of
that field's crop. A reading dated in the future is refused. The same count
sent again by the same device, because the first answer was lost on the way
back, is kept once and answers `stored: 0`. Two traps with the same catch are
two readings.

### Limits

| Limit | Value | Why |
|---|---|---|
| Live devices per farm | 8 (`MAX_DEVICES_PER_FARM`) | a field has a handful of traps and one station |
| Posts per device per hour | 120 (`MAX_DEVICE_POSTS_PER_HOUR`) | ten times what an hourly probe needs; stops a stuck firmware loop |
| Readings per request | 31 (`MAX_SENSOR_DAYS_PER_POST`) | a month of catch-up, not a million rows |

The rate limit is counted **per device, not per IP**: a village shares one
mobile tower, and a per-IP bucket there would have one farmer's trap counter
locking out the next farmer's.

### What the readings do

- Sensor days replace the regional forecast for that farm and day in the risk
  engine (`engine/weather.merge_sensor`): the canopy is what the fungus feels,
  not the district.
- Trap counts are scored against the ICAR action level for the pest
  (`engine/risk.score_traps`). That level is moths per trap per night, so
  several traps in one field are added up: all their moths over all their
  trap-nights. A device that sends a different count for a night it already sent
  is correcting itself, and the later one stands.
- **Leaf wetness** is the one measurement no forecast carries. Where a rule
  names a sourced infection period (`leaf_wetness_min_h` in
  `kb/risk_rules.json`, with `leaf_wetness_source` saying where the number came
  from), a device measuring at least that many hours in one night inside the
  favourable run raises the alert's level by one. It never lowers or cancels an
  alert: a sensor sited in the wind, or reading low, must not be able to
  silence a warning the regional weather stands behind. Today one rule carries
  a threshold — maize gray leaf spot, 11 hours (Ohio State University Extension
  PLPATH-CER-05). Others will be added as each number is read off a source.

### A device for the demo

`scripts/simulate_device.py` is a device, in a script: it holds a token and
posts over HTTP exactly as firmware would. Nothing on the server is
special-cased for it — revoke its token and it stops, like any other device.

```bash
python3 scripts/simulate_device.py --token ark_... --days 7 --wet
python3 scripts/simulate_device.py --token ark_... --trap cotton_pink_bollworm --count 48
python3 scripts/simulate_device.py --token ark_... --every 60
```

`--wet` sends the humid, long-leaf-wetness spell that fires the disease rules;
`--dry` the opposite. Both are plainly synthetic, which is why it lives in
`scripts/` and not in the app.

### Not built

- No MQTT, no LoRaWAN gateway, no vendor webhook. HTTP with a bearer token is
  the whole contract; a gateway that speaks it can bridge anything else.
- No firmware in this repository. The simulator is the reference client.

---

## 2. Lab referral: sending a sample to a plant clinic

`backend/kb/plant_clinics.json`, `app/services.refer_to_lab`,
`POST /api/cases/{id}/referral/result`

### The directory

40 entries: the Krishi Vigyan Kendra networks of Maharashtra's four state
agricultural universities, the four universities themselves, and ICAR-CICR
Nagpur for cotton. Every entry was copied from the institution's own page on
22 December 2026 (the Konkan on 25 December) and carries that page in its
`source`.

Rules this file keeps, enforced at load (`kb.validate_clinics`):

- **Nothing is invented.** Several KVKs publish no telephone number of their
  own; those are stored with `phone: null` and the referral shows the
  university behind them instead. A guessed number is worse than none.
- **Institutional lines only.** Some sites list officers' personal mobile
  numbers. Those are left out.
- **Every lab must be reachable** — its own number, its email, or its
  university's — and must name its source.
- **Every address is published by the centre or by ICAR.** The MPKV page that
  gives the telephone numbers of its seventeen centres prints no addresses, so
  those were read on 23 December 2026 from each centre's own site or, where it
  has none, from [ICAR's list of KVK addresses](https://icar.org.in/en/node/15040);
  `source` names both pages. Were an address ever missing, the farmer's card
  gives the district and tells them to ring for the way.

The Konkan's four centres (Lanja, Roha, Kosbad Hill, Kirlos) and Dr. Balasaheb
Sawant Konkan Krishi Vidyapeeth come from the university's own directory of
telephone numbers, the centres' pages it links to, and
[ICAR's KVK Telephone Directory](https://icar.org.in/sites/default/files/inline-files/KVK-TELEPHONE-Directory-2020.pdf).
No centre is published for Thane, Mumbai or Mumbai Suburban: a farmer there is
offered the same university's nearest one, and the officer can pick any other.

### Picking the nearest

`kb.labs_for(district, crop, at)` orders: the farmer's own district → the rest
of the jurisdiction of the university covering that district → everybody else.
Inside the last two the order is by distance between district towns, because a
farmer carrying a sample travels by bus from one to the other. At the same
distance, a centre that publishes its own telephone comes first.

An institute that lists the crops it works on (ICAR-CICR, cotton) goes last for
any other crop, even in its own district.

The towns are in `district_towns`: the coordinates of each district's
headquarters from Wikidata (CC0), read on 23 December 2026, with the item id
beside each. The towns and not the district items, whose own points were wrong
by up to 200 km for Solapur, Dharashiv and Jalgaon. The distances are straight
lines between towns, good for ordering and nothing finer. A field in a district
with no town listed is placed by its own position.

### The loop

1. The officer ticks **Refer sample to a plant clinic / KVK** on the decision
   and picks a clinic (the district's own is the default).
2. A `LabReferral` row is written and the case goes to **`pending_lab`** — out
   of the queue, because there is nothing to do but wait, and not counted as
   answered, because the answer is a fortnight away in a jiffy bag. The farmer
   still gets the officer's provisional verdict and advice in the meantime.
3. The farmer's screen shows the clinic's name, address, a telephone button, the
   case number to pack with the sample, and the sampling steps — what to cut, how to pack it, what to write on the slip
   — in their own language. Insects get two extra steps, because a caterpillar
   posted in a polythene bag arrives as a smear. The steps follow university
   plant-clinic submission guidance (Mississippi State M1562; University of
   Illinois Plant Clinic); no Indian lab publishes a submission form to point at.
4. `POST /api/cases/{id}/referral/result` records what came back. If the clinic
   disagrees, the Confirmation is **amended**, the district's label prior is
   corrected rather than left holding both answers, the advice is rebuilt for
   the label that is actually there, and the neighbours are warned about it.
   The farmer is told either way — "the laboratory agrees" is also news when you
   have waited a fortnight — and a case that was waiting closes. Warnings the
   wrong label sent to the neighbours are taken back, except where somebody
   already answered one, or where another confirmed case within 5 km still
   stands behind it: that warning is handed to the other case. The officer's
   first verdict and note stay on the record (`Confirmation.officer_label`), but
   the farmer, Krishi and the office's lists credit the new label to the
   laboratory and no longer show the note.
5. If the farmer reports that the crop **got worse** while the sample is away,
   the case returns to the officer's queue at once with the sample still out. A
   new verdict then amends the first, and the case goes on waiting. If the
   result comes before that verdict, it is recorded and the farmer is told, but
   the case stays open: the officer still owes an answer.
6. `POST /api/cases/{id}/referral/withdraw` is the way out when no result is
   coming: the case goes back in the queue to be answered from what is known.
   Ending the season or erasing the account withdraws a waiting sample too.

The officer's turnaround is measured to the verdict, not to the case closing:
the laboratory's fortnight is not theirs.

### Not built

- No electronic submission to any lab: the sample travels by hand, and this
  records where it went and what came back. No Indian plant clinic publishes an
  API to submit to.
- No fees, no appointment booking, no sample tracking number — none of the
  listed clinics publishes any of them.

---

## 3. Outside services the app calls

Every key lives in `.env` on the server (`.env.example` names them all) and
none reaches the browser. On a laptop every service is optional: with no keys at
all the app starts, the tests pass, and each feature falls back as the last
column says. Production insists on the few it cannot do without, and says which.

### Weather, soil and satellites

Sent: the field's coordinates and nothing about the farmer.

| Service | What for | Key | Without it |
|---|---|---|---|
| Open-Meteo forecast and archive | The hourly weather behind the weather screen, the weather rules, the risk alerts, the water balance and the harvest date | none (rate-limited per address) | OpenWeather's forecast, then the last answer for that place, dated and marked old; never a guess |
| OpenWeather | The sky observed now, over the model's; the forecast when Open-Meteo refuses | `OPENWEATHER_API_KEY` | The model's own "now", labelled as modelled |
| MOSDAC (Space Applications Centre, ISRO) | Rain that fell: INSAT-3DS Hydro-Estimator, every half hour at about 4 km. It replaces the model's rain for past days | `MOSDAC_USERNAME`, `MOSDAC_PASSWORD` | The model's past rain |
| AgroMonitoring | Field greenness (NDVI, Sentinel-2 and Landsat 8) and satellite soil moisture | `AGRO_API_KEY` | The satellite card is not shown, and no greenness drop is raised |
| ISRIC SoilGrids | Soil pH where there is no probe and no Soil Health Card | none | No pH is given. When it is, it says "estimated" |

### Place names and maps

| Service | What for | Sent | Without it |
|---|---|---|---|
| BigDataCloud | The village's name, at sign-up, when the farmer presses "Use my location" | The point, rounded to about 110 m, from the farmer's own browser | Nominatim |
| OpenStreetMap Nominatim | The same, when BigDataCloud gives nothing | The rounded point, from the server, one request a second for the whole deployment | The farmer types the village |
| OpenStreetMap tiles | The office's hotspot map | Which part of the map an officer is looking at | `VITE_MAP_TILE_URL` names another provider, which a deployment with real traffic should use: OSM's public tiles are for light use |

### Language and voice

| Service | What for | Sent | Without it |
|---|---|---|---|
| Bhashini (MeitY) | First choice for reading aloud, for spoken questions, and for translating an expert's note | The sentence or the recording (`BHASHINI_INFERENCE_KEY`) | Sarvam |
| Sarvam AI | The same, when Bhashini does not answer | The same (`SARVAM_API_KEY`, or a pool in `SARVAM_API_KEYS`) | The phone's own voice, where it has one for the language, and otherwise silence: an English voice reading Marathi is worse. A note is shown as the expert wrote it, and says so |
| Groq (`openai/gpt-oss-20b`) | Reading a messy question, and phrasing what the app's own lookups returned | The question and the lookups, with names, phone, email and village replaced by markers (`GROQ_API_KEY`, `GROQ_API_KEYS`) | Krishi and Darpan answer from keywords, authored topics and fixed sentences |

The app's text is not translated while anyone waits. Every advisory, alert and
screen comes from a committed translation memory (`backend/kb/i18n/`,
`frontend/landing/src/locales/`), built once by `backend/translate_i18n.py`.

**What the language model may and may not do.** This is grounded generation. It
calls the app's own lookups, and phrases what they returned; before anyone
reads it, `app/grounding.py` checks that every number, amount, pesticide and
problem in the answer came from a lookup, and drops the answer for a fixed one
if not. A chemical can appear, last, and only from the advisory's CIB&RC-checked
ladder. Diagnoses, advisories, alerts and the spray check's verdicts are never
written by it.

### Reaching people

| Service | What for | Sent | Without it |
|---|---|---|---|
| Any SMTP server | Sign-in codes, warnings, the morning summary | The message (`SMTP_*`, `EMAIL_FROM`) | Written to a folder on a laptop; production refuses to start |
| Web Push | Notifications when the app is closed | The notice, encrypted to the phone (`VAPID_PRIVATE_KEY`) | A key is made on a laptop; production refuses to start |
| MSG91 or Twilio | SMS: codes, warnings, the expert's answer, the day-4 question and the farmer's 1, 2 or 3 back | The number and the text (`SMS_BACKEND` and its keys) | `off`: no SMS, and the server says at start-up what that costs. `outbox`: written to a file, and shown on the office's Today page |
| Cloudflare Turnstile | The "are you a person" box before a code is sent | The box's token (`TURNSTILE_SITEKEY`, `TURNSTILE_SECRET`) | No box; the rate limits still hold |

SMS through MSG91 needs templates registered with an Indian operator (DLT).
The code for it is built and tested. The registration is a business's
paperwork and has not been done; `python dlt_sheet.py` (in `backend/`) writes
the steps, with every message ready to paste, to `SMS_SETUP.md` in this folder
(yours to keep: it is not in the repository).

### Data fetched once and committed

Kisan Call Centre calls and district codes (data.gov.in), pesticide use (MoSPI
eSankhyiki and DPPQS), the CIB&RC register, WHO's hazard classes, IMD rainfall
normals and ICAR's technology repository are read by the scripts in `data/` and
kept as files in `backend/kb/`. Nobody's request waits for them. Where each
came from is in [`data/DATASETS.md`](../data/DATASETS.md).

### Not built

- No "safe to spray" answer from any service. The spray check can only refuse.
- No voice in Odia: Bhashini's Odia speech did not answer. Odia is understood
  and answered in writing by Krishi, and is not in the menu.
- No IVR and no WhatsApp.
