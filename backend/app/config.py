# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Every tunable constant lives here and nowhere else.

The decision thresholds are module constants, not environment settings, so
nobody can quietly loosen them before a demo. A threshold literal in another
file is a bug.
"""

from __future__ import annotations

import json
import os
import re
from email.utils import parseaddr
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR.parent / ".env")  # secrets only (API keys); never thresholds


def _flag(name: str, default: bool) -> bool:
    """An on/off setting, with a default that may differ in production."""
    raw = os.environ.get(name)
    return default if raw is None else raw.strip().lower() in ("on", "1", "true", "yes")


ENV = os.environ.get("ANNRAKSHAK_ENV", "dev").strip().lower()
PROD = ENV in ("prod", "production")
"""What this process is: a laptop, or a server with farmers' data on it.

Several settings are convenient on a laptop and wrong in front of real users —
a one-tap demo sign-in, experts who verify themselves, a cookie that will
travel over plain HTTP. Each of those now defaults the safe way when
ANNRAKSHAK_ENV=production, and start_checks() below refuses to start if one of
them has been turned back on by hand without the operator saying so."""

WEB_DIR = Path(os.environ["ANNRAKSHAK_WEB_DIR"]) if os.environ.get("ANNRAKSHAK_WEB_DIR") else None
"""The built browser app, served by this process when set (the Dockerfile sets
it). One origin for the app and the API: a first-party session cookie, no CORS,
and a farmer's photographs fetched with the viewer's own session."""

ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in
                   (os.environ.get("ANNRAKSHAK_ORIGINS") or "").split(",") if o.strip()]
"""Where the browser app is served from, when that is not the same origin as
this API. Empty is the normal case: one host serves both (see the Dockerfile),
and then no cross-origin request happens at all."""

PUSH_HOSTS = tuple(h.strip().lower() for h in
                   (os.environ.get("ANNRAKSHAK_PUSH_HOSTS")
                    or "fcm.googleapis.com,android.googleapis.com,.push.services.mozilla.com,"
                       ".notify.windows.com,.push.apple.com").split(",") if h.strip())
"""Where a push subscription may point. A subscription endpoint is a URL the
browser hands us and the server later posts to, so an unchecked one turns this
service into an HTTP client for whoever asks — including at addresses only this
machine can reach. A leading dot matches any host under that domain. Set
ANNRAKSHAK_PUSH_HOSTS to add a self-hosted push service."""

def _hops(name: str) -> int:
    """How many proxies in front of this server append to X-Forwarded-For:
    off is none, on is one, a number is that many."""
    raw = (os.environ.get(name) or "").strip().lower()
    if raw.isdigit():
        return int(raw)
    return 1 if raw in ("on", "true", "yes") else 0


TRUST_PROXY = _hops("ANNRAKSHAK_TRUST_PROXY")
"""How many proxies in front of this process set X-Forwarded-For: 0 for none,
1 for the usual TLS proxy on the same host ("on" means 1).

Each proxy appends the address it saw to the right of that header, and a
client can write anything it likes to the left. So the caller is read from
the right, this many hops in — never from the left, which is whoever the
caller said they were. Left at 0 behind a proxy, every request seems to come
from the proxy, and one stranger asking for twenty codes locks the whole
state out of sign-in."""
TRUST_PROXY_SET = os.environ.get("ANNRAKSHAK_TRUST_PROXY") is not None
"""Whether the operator said anything at all; production must (start_checks)."""

LOG_FORMAT = (os.environ.get("ANNRAKSHAK_LOG_FORMAT") or ("json" if PROD else "text")).strip().lower()
"""json on a server, one object per line with a request id (app/logs.py);
text on a laptop, where a person reads them as they scroll past."""

METRICS_TOKEN = (os.environ.get("ANNRAKSHAK_METRICS_TOKEN") or "").strip()
"""The bearer token a scraper presents for /metrics in production (app/metrics.py).
Unset there, /metrics answers 404 to everyone: request rates and outbound counts
are not a secret, and they are not public business either."""

PUBLIC_DOCS = _flag("ANNRAKSHAK_PUBLIC_DOCS", not PROD)
"""/docs and /openapi.json. On for a laptop and for a judge reading the API;
off in production, where the schema of an authenticated API is not public
business."""

SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY")
SARVAM_API_KEYS = list(dict.fromkeys(
    k.strip() for k in [*(os.environ.get("SARVAM_API_KEYS") or "").split(","), SARVAM_API_KEY or ""] if k.strip()))
"""Every Sarvam key we may use, rotated; one out of credits is benched and the next takes over."""
BHASHINI_INFERENCE_KEY = os.environ.get("BHASHINI_INFERENCE_KEY")
"""MeitY Bhashini: the first choice for translation, speech and transcription
(app/bhashini.py). Sarvam, when its keys are set, is the fallback."""
BHASHINI_COMPUTE_URL = os.environ.get(
    "BHASHINI_COMPUTE_URL", "https://dhruva-api.bhashini.gov.in/services/inference/pipeline")
BHASHINI_TRANSLATE_SERVICE = "ai4bharat/indictrans-v2-all-gpu--t4"
_IA, _DR = "ai4bharat/indic-tts-coqui-indo_aryan-gpu--t4", "ai4bharat/indic-tts-coqui-dravidian-gpu--t4"
BHASHINI_TTS_SERVICE = {"en": "ai4bharat/indic-tts-coqui-misc-gpu--t4",
                        "hi": _IA, "mr": _IA, "bn": _IA, "gu": _IA, "pa": _IA, "od": _IA,
                        "ta": _DR, "te": _DR, "kn": _DR, "ml": _DR}
_ASR_IA, _ASR_DR = ("ai4bharat/conformer-multilingual-indo_aryan-gpu--t4",
                    "ai4bharat/conformer-multilingual-dravidian-gpu--t4")
BHASHINI_ASR_SERVICE = {"en": "ai4bharat/whisper-medium-en--gpu--t4", "hi": "ai4bharat/conformer-hi-gpu--t4",
                        "mr": _ASR_IA, "bn": _ASR_IA, "gu": _ASR_IA, "pa": _ASR_IA, "od": _ASR_IA,
                        "ta": _ASR_DR, "te": _ASR_DR, "kn": _ASR_DR, "ml": _ASR_DR}
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GROQ_API_KEYS = list(dict.fromkeys(
    k.strip() for k in [*(os.environ.get("GROQ_API_KEYS") or "").split(","), GROQ_API_KEY or ""] if k.strip()
)) if os.environ.get("ANNRAKSHAK_LLM") != "off" else []
"""Groq keys, used in turn (see llm._chat). The language model reads what a
farmer typed and phrases facts the server computed — it never supplies one.
Without a key Krishi falls back to its own matcher and loses nothing it can
promise."""
GROQ_MODEL = "openai/gpt-oss-20b"
"""Chosen by measurement on 28 questions typed the way farmers actually type
(Hinglish, romanised Marathi, typos): it routed 25 right where Krishi's own
matcher managed 16, and refused all 4 off-topic questions. ~0.5 s on Groq."""
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
LLM_TIMEOUT_S = 10.0
"""The longest one request to Groq may take."""
LLM_CONNECT_S = 3.0
"""The longest to wait for Groq to pick up at all. A network that swallows
packets never says no, and ten seconds of silence is no better than three."""
LLM_QUESTION_S = 20.0
"""All the model's time in one question, over every call and every key. With
the service hung, twelve keys at ten seconds each kept a farmer waiting two
minutes for the fixed answer the app had ready all along."""
OPENWEATHER_API_KEY = os.environ.get("OPENWEATHER_API_KEY")
AGRO_API_KEY = os.environ.get("AGRO_API_KEY")  # AgroMonitoring: satellite NDVI and soil per field  # optional; Open-Meteo is the keyless fallback
MOSDAC_USERNAME = os.environ.get("MOSDAC_USERNAME")
MOSDAC_PASSWORD = os.environ.get("MOSDAC_PASSWORD")
"""ISRO MOSDAC account (https://mosdac.gov.in/signup/) for INSAT-3DS satellite
rainfall. Optional: without it past rain stays the weather model's estimate."""
MOSDAC_DATASET = os.environ.get("MOSDAC_DATASET", "3SIMG_L2B_HEM")
if len(MOSDAC_DATASET) > 40:  # the width of sat_rain.dataset; a longer id would fail every ingest
    raise SystemExit(f"MOSDAC_DATASET is {len(MOSDAC_DATASET)} characters; the longest this app stores is 40")
"""INSAT-3DS Hydro-Estimator rain rate; 3RIMG_L2B_HEM is INSAT-3DR's."""
SARVAM_TTS_MODEL = "bulbul:v3"
SARVAM_STT_MODEL = "saaras:v3"
SARVAM_TRANSLATE_MODEL = "sarvam-translate:v1"
SARVAM_SPEAKER = "shubh"  # bulbul:v3 default; v2 voices are rejected by v3
SARVAM_LANG = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN", "bn": "bn-IN", "ta": "ta-IN", "te": "te-IN",
               "kn": "kn-IN", "ml": "ml-IN", "gu": "gu-IN", "pa": "pa-IN", "od": "od-IN"}
KB_DIR = BACKEND_DIR / "kb"
DATA_DIR = Path(os.environ.get("ANNRAKSHAK_DATA_DIR", BACKEND_DIR / ".data"))
UPLOAD_DIR = DATA_DIR / "uploads"
CONFIRMED_EXPORT_DIR = Path(os.environ.get("ANNRAKSHAK_CONFIRMED_DIR",
                                           BACKEND_DIR.parent / "data" / "processed" / "confirmed"))
"""Where ml/export_confirmed.py copies expert-confirmed farmer photos for the
next training run, one file per photo named c<confirmation>_d<diagnosis>.jpg.
The copies are still the farmer's photographs: erasing the farmer, or deleting
the field, removes them here too (erasure.forget_photos)."""
CONFIRMED_MANIFEST = CONFIRMED_EXPORT_DIR.parent / "confirmed.csv"
WEATHER_CACHE_DIR = DATA_DIR / "weather"
DB_URL = os.environ.get("ANNRAKSHAK_DB_URL", f"sqlite:///{DATA_DIR / 'annrakshak.db'}")

# --- Confidence gate -------------------------------------------------------
# Starting values, to be re-fit once the trained model's calibrated confidence
# distribution on a held-out field set is known.

GATE = 0.70
"""Top-1 at or above this, and clear of the runner-up by MARGIN → advise."""

FLOOR = 0.40
"""Top-1 below this → the model has nothing useful to say; escalate."""

MARGIN = 0.15
"""Minimum top-1 minus top-2 gap to call a prediction clear. Below → ask."""

MIN_VEGETATION_FRACTION = 0.08
"""Below this share of plant-coloured pixels the photo is not a crop photo and
is rejected before the classifier's softmax is trusted. A softmax with no
reject class always puts its mass somewhere, even on a photo of a shoe.
Measured on the 835 ICAR images: 10 (1.2%) fall below it, mostly insects shot
off the plant; flat wood, cardboard, soil, skin and grey all score 0."""

CLEARLY_VEGETATION = 0.35
"""At or above this share of plant-coloured pixels the photo IS of a plant,
whatever the familiarity score says. The two are independent: familiarity asks
"have I seen photos like this?", which a farmer's wide phone shot of a chewed
whorl can fail honestly. Telling that farmer "this is not a crop photo, take
another" is the worst answer the app can give, so above this bar an unfamiliar
photo goes to an expert instead of back to the farmer. Measured on the 44
out-of-scope photos in the familiarity check: 32 of them fall below it."""

BLUR_BAR = 29.8
"""Below this sharpness (variance of the Laplacian at vision.SHARP_WORK px) a
photo is too blurred to read, and the farmer is asked to hold steady and take
it again (BLURRY). Fitted by ml/fit_photo_checks.py (2026-12-16) to turn away
1% of genuine validation photos. On the test photos it turns away
1.4% of genuine ones and, of the same photos damaged as a hurried
phone would: blur4 79%, blur6 100%, blur2 29%, jpeg10 1%.
Light blur (2 px) mostly passes: the model still reads it about as well, and
the gate's own bars handle the rest."""

MIN_HUE_SPREAD = 2.71
"""A photo the model finds unfamiliar goes to an expert only if it looks like
a plant: plenty of plant colour (CLEARLY_VEGETATION) and more than one colour
in it. Green cloth, a painted wall or a phone screen showing green is one hue
from edge to edge; a field photo, however strange, has yellowing, veins,
lesions, soil and sky. Below this circular spread of hue (vision.hue_spread)
an unfamiliar photo is sent back instead of queued for a person. Fitted by
ml/fit_photo_checks.py (2026-12-16) below all but 1% of genuine validation
photos (0.8% of test photos); a genuine photo meets it only if it is also
unfamiliar."""

TARGET_PRECISION = 0.95
"""How often a class the app answers on its own should be right. ml/tune_gate.py
chooses each class's bar to reach it on the validation photos; a class that
falls short on the test photos at that bar is named on the model card and in
the README (gate.short_of_target), not averaged away into the pooled figure."""

TARGET_GATE = {
    "cotton_alternaria_leaf_spot": 0.75,
    "maize_maydis_leaf_blight": 0.75,
    "maize_turcicum_leaf_blight": 0.95,
    "rice_bacterial_leaf_streak": 0.95,
    "rice_bacterial_panicle_blight": 0.95,
    "rice_blast": 0.95,
    "rice_downy_mildew": 0.95,
    "rice_hispa": 0.95,
    "rice_sheath_blight": 0.95,
    "rice_tungro": 0.90,
    "soybean_rust": 0.90,
    "soybean_septoria_brown_spot": 0.95,
    "soybean_tobacco_caterpillar": 0.95,
    "soybean_yellow_mosaic": 0.95,
}
"""Classes the model names less reliably than the rest must clear a higher
bar before the app advises them — in the photo gate and for a 'strong' view
in the live walk. Chosen by ml/tune_gate.py on the validation photos (2026-12-24),
the lowest bar reaching 0.95 precision, or, where no bar
reaches it, the bar that does best — those are marked (best) and want more
field photographs rather than more arithmetic. Validation precision at the
global gate -> at the bar, then the same bar on the test photos, which no
choice looked at:
cotton alternaria leaf spot 0.938 -> 1.000 at 0.75 (recall 0.789); test 14/17;
maize maydis leaf blight 0.864 -> 0.905 at 0.75 (recall 0.905) (best); test 20/22;
maize turcicum leaf blight 0.795 -> 0.879 at 0.95 (recall 0.829) (best); test 52/55;
rice bacterial leaf streak 0.894 -> 0.974 at 0.95 (recall 0.881); test 37/37;
rice bacterial panicle blight 0.855 -> 0.902 at 0.95 (recall 0.979) (best); test 47/53;
rice blast 0.825 -> 0.942 at 0.95 (recall 0.651) (best); test 312/333;
rice downy mildew 0.753 -> 0.892 at 0.95 (recall 0.763) (best); test 57/62;
rice hispa 0.879 -> 0.953 at 0.95 (recall 0.823); test 190/196;
rice sheath blight 0.823 -> 0.930 at 0.95 (recall 0.707) (best); test 61/71;
rice tungro 0.913 -> 0.951 at 0.90 (recall 0.836); test 312/330;
soybean rust 0.919 -> 0.954 at 0.90 (recall 0.741); test 222/224;
soybean septoria brown spot 0.634 -> 0.789 at 0.95 (recall 0.349) (best); test 21/24;
soybean tobacco caterpillar 0.896 -> 0.953 at 0.95 (recall 0.696); test 215/220;
soybean yellow mosaic 0.854 -> 0.914 at 0.95 (recall 0.681) (best); test 77/80.
Between GATE and this bar the gate asks the look-alike question or sends the
photo to an expert. Drop an entry once expert confirmations show the class
holds up on farmers' field photos."""
assert all(v >= GATE for v in TARGET_GATE.values())


HEALTHY_GATE = 0.92
"""How sure one photo must be before the farmer is told the plant is healthy.

The other bars are about right answers per answer given (TARGET_PRECISION), and
at GATE "healthy" passes that easily. But its mistakes are the costliest the
app can make: a sick plant called healthy gets no advice, no follow-up and no
expert while the disease spreads. So it has a bar of its own, chosen by
ml/tune_gate.py on the validation photos (2026-12-24) as the lowest that stops
70% of those misses: 15 sick plants called healthy at GATE, 4 at this
bar. On the test photos, which no choice looked at, 27 became 9, and 117 of
962 healthy plants go to an expert instead of being told so."""


def gate_for(target: str) -> float:
    if target.endswith("_healthy"):
        return max(HEALTHY_GATE, TARGET_GATE.get(target, GATE))
    return TARGET_GATE.get(target, GATE)


MIN_TEST_PHOTOS = 30
"""Held-out photos a class must have been scored on before the app advises it
on its own. Seven photos all right is still a 95% lower bound near 0.59: no
bar measured on so few means anything. Below this a class is asked about
(when a field question separates it from the runner-up) or sent to an expert,
and the model card shows it as still learning."""

FEW_TEST_PHOTOS: dict[str, int] = {
    "cotton_alternaria_leaf_spot": 28,
    "maize_aphid": 7,
    "maize_curvularia_leaf_spot": 7,
    "maize_downy_mildew": 8,
    "maize_maydis_leaf_blight": 23,
    "rice_false_smut": 22,
    "rice_skipper": 7,
    "rice_white_stem_borer": 7,
}
"""Classes the deployed model was scored on fewer than MIN_TEST_PHOTOS test
photos of, with the count. Counted by ml/tune_gate.py on the test split (2026-12-24).
Drop an entry once more photos (or expert confirmations) take it past the
minimum."""


CONFIRM_LOOKALIKE: dict[str, str] = {
    "rice_blast": "rice_brown_spot",
}
"""Classes that stay below the target precision at every bar, and whose
mistakes are mostly one look-alike that a field question separates. When the
model names one of these above its bar, the farmer is asked that question
before the advice (LOOKALIKE_CONFIRM); the answer settles it the way it does
for two close guesses. Measured by ml/tune_gate.py on the validation photos (2026-12-24):
rice blast: 12 of 206 advised were wrong, 9 of them rice brown spot."""


def lookalike_for(target: str) -> str | None:
    """The class this one is most often wrongly advised in place of, when no bar
    makes it reliable and a field question tells the two apart."""
    return CONFIRM_LOOKALIKE.get(target)


# --- Learning from field confirmations -------------------------------------

PRIOR_FULL_COUNT = 10
"""Net expert confirmations (confirmed minus corrected) that earn the full
PRIOR_MAX_BIAS nudge for a label in a district."""

PRIOR_MAX_BIAS = 0.05
"""Cap on the additive nudge a label's local confirmation history may apply to
a model confidence before the gate sees it."""

# The nudge re-ranks close guesses; gate.decide judges every bar and every gap
# on the model's own confidence when the nudge would raise it (gate.evidence),
# so history never carries a prediction across a bar. Keeping the cap well
# under MARGIN also keeps the re-ranking to guesses that were close anyway.
assert PRIOR_MAX_BIAS < MARGIN
assert PRIOR_MAX_BIAS < GATE - FLOOR

# --- Risk, spread and follow-up --------------------------------------------

SPREAD_RADIUS_KM = 5.0
"""Same-crop farms within this radius of a confirmed case get a spread alert."""

MAX_RISK_ALERTS_PER_FARM_PER_DAY = 3
"""Weather/phenology alerts per farm per day. Spread and trap alerts bypass
this: a confirmed neighbour or a trap over threshold is stronger evidence."""

MAX_FARMS_PER_ACCOUNT = 20
"""Fields one farmer's account may hold. Sign-up takes up to six; a family
working twenty plots is a large holding. Every field is a weather lookup on
each sweep, and the email, push and diagnosis allowances are counted per
field, so an account with no ceiling could multiply all of them at will."""
FARMS_ADDED_PER_DAY = 10
"""Fields one account may add in a day, under the ceiling above: a farmer
setting up a season adds a few; a script adds them all at once."""

MAX_ADVISORIES_PER_OFFICER_PER_HOUR = 12
"""An advisory reaches every farm of a crop in a district. A dozen an hour is a
busy outbreak; more than that is a mistake or a script."""
DEMO_SIGNINS_PER_ADDRESS = 30
"""One-tap demo sign-ins from one address in a quarter hour. A demo's
allowances are kept per session, so that one judge's loop does not starve the
next; this is what stops a script making itself a fresh session, and a fresh
allowance, on every request. A room of judges on one network is well inside it."""
DEMO_SIGNINS_UNPLACED = 300
"""One-tap demo sign-ins in a quarter hour from every caller together, when
the server cannot tell callers apart (limits.place: every request arrives from
a tunnel or dev server on this machine). A demo ends with its tab, so a hall of
judges opening tabs spends a few hundred; a script minting sessions stops here."""

SATELLITE_MAX_AGE_DAYS = 10
"""A greenness drop older than this no longer corroborates today's weather rule:
monsoon cloud can leave the last clear scene a fortnight behind."""

WEATHER_PAST_DAYS = 7
WEATHER_FORECAST_DAYS = 7
WEATHER_TIMEOUT_S = 10
WEATHER_CACHE_MAX_AGE_H = 12
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

REDIS_URL = os.environ.get("REDIS_URL")
"""Upstash/any Redis: shared cache, rate limits, one-watcher lease, cross-instance events. Optional."""

AGRO_CACHE_MINUTES = 30
"""Hour-by-hour agro-weather is re-fetched at most this often per location."""

# --- Sign-in (OTP) and roles ------------------------------------------------

AUTH_ENFORCE = os.environ.get("ANNRAKSHAK_AUTH", "on") != "off"
"""Every farm, problem, alert and expert endpoint checks who is asking. Tests
of the older flows turn it off; the auth tests turn it on."""
DEMO_LOGIN = _flag("ANNRAKSHAK_DEMO_LOGIN", not PROD)
"""'Try the demo' sign-in to the seeded demo farms / a demo expert. Off in production."""
OTP_CHANNEL = "email"
"""Where a one-time code goes when SMS cannot carry it: an officer's code, a
code for an email address, and a farmer's code whenever SMS_BACKEND is off or
the send failed. A farmer who signs in with a mobile number gets their code by
SMS once a provider is configured (app/sms.py); see the SMS section below."""
EXPERT_AUTO_VERIFY = _flag("ANNRAKSHAK_EXPERT_AUTO_VERIFY", not PROD)
"""Whether this build takes an officer's sign-up form at its word: both the
badge and the rank. On, a sign-up is verified and a supervisory post carries a
supervisor's authority, which is what lets a laptop and a judge's walkthrough
have somebody who can route a backlog with nobody around to appoint them. Off,
the post is only the claim the form made and the district office grants both
(POST /api/officials/officers/{id}/verify). Production sets this off; the first
supervisor on a new production database is appointed by whoever runs the
server, `python -m app.admin make-supervisor`, since by design no sign-up can
make one and seed.py makes only the demo officer, who never crosses into real
farmers' cases."""
# --- Cloudflare Turnstile (the "are you a person" box on sign-in) ---------

TURNSTILE_SITEKEY = os.environ.get("TURNSTILE_SITEKEY", "1x00000000000000000000AA")
TURNSTILE_SECRET = os.environ.get("TURNSTILE_SECRET", "1x0000000000000000000000000000000AA")
"""Cloudflare's own test pair by default: a real widget, a real verification
call, and nothing refused. Replace both with the site's keys and the same code
starts turning scripts away. Set either to empty to take the box off entirely.

Cloudflare publishes other test keys worth knowing while building this:
  2x00000000000000000000AB / 2x0000000000000000000000000000000AA  always fails
  3x00000000000000000000FF                                        always asks"""

#: Cloudflare's published test secrets. Every one of them is a decision made
#: before the request arrives — always pass, always fail, already spent — so a
#: site running on any of them has a box that asks and an answer that was
#: never in doubt. `start_checks` refuses to let production start on one.
TURNSTILE_TEST_SECRETS = frozenset({
    "1x0000000000000000000000000000000AA",  # always passes
    "2x0000000000000000000000000000000AA",  # always fails
    "3x0000000000000000000000000000000AA",  # token already spent
})

#: How many live field calls one worker will carry at once. Every frame of every
#: call runs the photo model on a worker thread, so beyond a point more callers
#: buy nothing: each frame waits longer, the coaching falls behind what the
#: camera is pointed at, and the calls start timing out together. Better to tell
#: the next caller to try again in a minute than to spoil the calls in progress.
#: Raise it on a machine with more cores, or where the model runs on a GPU.
LIVE_MAX_CALLS = int(os.environ.get("ANNRAKSHAK_LIVE_MAX_CALLS") or 12)

#: How many of those a single account may hold at once. A cap counted only in
#: total is a cap one signed-in caller can fill by itself, which is a cheap way
#: to shut the feature off for everybody else.
LIVE_MAX_PER_CALLER = int(os.environ.get("ANNRAKSHAK_LIVE_MAX_PER_CALLER") or 2)

OTP_DIGITS = 6
OTP_TTL_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = 30
OTP_WRONG_PER_DEVICE = 10
"""Wrong codes one device may type for one number or email in a day before it
is made to wait. A device is the browser that asked for the code (its holder
cookie) or the address it asked from, so clearing cookies does not start a
new count; a browser the owner has signed in on before is its own mark
instead of the address, which a whole village may share (auth._device).

Five tries a code and five codes a quarter hour was 2,400 guesses a day at one
officer's account, every day. Past this many the device waits OTP_BACKOFF_MINUTES
after every wrong code, twice as long for every OTP_BACKOFF_STEP more, up to
OTP_BACKOFF_MAX_HOURS. The wait stops new codes, and codes collected beforehand
are no way around it: one address may hold only as many live ones as this
allowance covers, so a wait buys it five guesses at the most (auth._hoarding_wait).
That is some tens of guesses a day from one place instead of thousands.

It is the guesser who waits, not the number. A pause on the number itself
was a way to lock a farmer out of their own account for a day: anyone who
knew the number could type fifteen wrong codes at it."""
OTP_WRONG_PER_DAY = 30
"""Wrong codes one number or email may take in a day, from everywhere, before
it is treated as under attack from many places at once (a single device is
held to OTP_WRONG_PER_DEVICE well before this). Then a new code for it is sent
only after the same growing wait, a code is checked only from the browser it
was issued to, and the owner is told by email. The wait is bounded, the code
already on the owner's screen still works, and a browser the owner has signed
in on before (auth.known_device) is not slowed at all: slowed, never locked out."""
OTP_BACKOFF_MINUTES = 15
OTP_BACKOFF_STEP = 5
OTP_BACKOFF_MAX_HOURS = 6
OTP_LOCK_HOURS = 24
"""The window wrong codes are counted over."""
SESSION_HOURS = 24

#: How long a demo session lives on the server. A demo is somebody looking
#: around, not somebody with a crop in the ground: it should end when they
#: close the tab, and the cookie is written so the browser drops it then. This
#: is the backstop for the browsers that restore tabs and hand the cookie back.
DEMO_SESSION_MINUTES = int(os.environ.get("ANNRAKSHAK_DEMO_SESSION_MINUTES") or 60)
"""A session ends 24 hours after sign-in, however active it was; then sign in again."""
SINGLE_SESSION = True
"""Signing in ends the account's other sessions, so one account is open in one
browser at a time. Demo accounts are exempt: judges share them."""
COOKIE_SECURE = _flag("ANNRAKSHAK_COOKIE_SECURE", PROD)  # on behind HTTPS

SPENT_CODE_DAYS = max(1, int(os.environ.get("ANNRAKSHAK_SPENT_CODE_DAYS") or 1))
"""How long a used or expired one-time code is kept before the row goes.

A challenge row holds the address the code was sent to — of anyone who ever
asked for one, including people who never finished signing up. The code is good
for five minutes, so nothing needs the row a day later, and a table that only
ever grows is both a bill and a list of everybody's phone number. Never less
than a day: the day's wrong codes (OTP_WRONG_PER_DEVICE) are counted from these
rows."""

KNOWN_DEVICE_DAYS = int(os.environ.get("ANNRAKSHAK_KNOWN_DEVICE_DAYS") or 180)
"""How long a browser stays known to an account after it last signed in there
(models.OwnBrowser): a season and more, since a farmer may sign in once a
sowing. Logging out forgets it at once (auth.forget_device), and the mark opens
nothing: the code is still needed, and the browser waits out its own wrong
codes like any other."""
DEAD_SESSION_DAYS = int(os.environ.get("ANNRAKSHAK_DEAD_SESSION_DAYS") or 30)
"""How long a finished session is kept after it expired or was revoked — long
enough to answer "was this account signed in last week", not forever."""

# --- Notifications: in-app (SSE), phone (Web Push) and email ---------------

WATCH_ENABLED = os.environ.get("ANNRAKSHAK_WATCH", "on") != "off"
"""The background watcher (weather rules, risk run, pushes, emails). Tests turn it off."""
WATCH_MINUTES = 30
QUIET_HOURS = (21, 6)
"""Local hours [start, end) when only warnings are delivered; the rest wait for morning."""
MAX_PUSH_PER_FARM_PER_DAY = 4
"""Non-warning phone notifications per farm per day. Warnings are never held back."""
MAX_ALERT_EMAILS_PER_PERSON_PER_DAY = 3
"""Alert emails that reach one inbox in a day, across all of that person's
fields. Counted per field, a farmer with three plots could be sent nine."""
EMAIL_FAILURES_BEFORE_PAUSE = 3
"""Failed sends in a row to one inbox before the watcher stops asking the
relay every half hour and tries once every EMAIL_PAUSE_MINUTES instead. A
failure never uses up the allowance above — a relay that is down for the
morning must not cost the afternoon's storm warning — and the watcher never
gives up for the day either; it only asks less often."""
EMAIL_PAUSE_MINUTES = 60

ALERT_OPEN_DAYS = 1
"""How long an alert waits for the farmer's answer before it closes as
"expired": the day it was issued and the day after. An alert is "go and look
now"; one from ten days ago is not a task any more, and a list that only grows
teaches a farmer to stop reading it. A weather alert waits as long as the
weather it is about goes on, and closes a day after that (services._keep_open),
so closing one never loses a warning.
Officers still see an expired alert counted as no answer, never as nothing found."""
DIGEST_HOUR = 6
"""Local hour after which the daily farm summary email goes out. It stops at
the start of the quiet hours: a summary of "your crop today" that could not go
by then waits for tomorrow's, rather than arriving at 10 pm."""
PUBLIC_APP_URL = os.environ.get("ANNRAKSHAK_PUBLIC_URL", "http://localhost:5173").rstrip("/")

# Secrets and delivery settings (from .env; see .env.example)
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY")  # PEM; generated into DATA_DIR if unset
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT") or 587)
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
SMTP_SECURITY = os.environ.get("SMTP_SECURITY", "starttls")  # starttls | ssl | none
EMAIL_FROM = os.environ.get("EMAIL_FROM") or (f"AnnRakshak <{SMTP_USER}>" if SMTP_USER else "AnnRakshak <alerts@localhost>")
PROJECT_URL = "https://github.com/ankan00V/AnnRakshak"
"""Where this project really is: its code, and a page anyone can write to."""


def real_address(email_from: str) -> str | None:
    """The address in "Name <address>" when mail sent to it could arrive: not
    this laptop's own name, nor the one kept for tests."""
    address = parseaddr(email_from)[1]
    host = address.rpartition("@")[2]
    return address if "." in host and not host.endswith(".test") else None


def push_subject(email_from: str, public_url: str) -> str:
    """How a push service can reach whoever runs this server (RFC 8292's
    "sub"): the address its emails come from, or its public site.

    It was an address at a domain nobody had registered. A push service with a
    complaint about our traffic would have written to nobody, and the next
    thing it does is refuse the notifications. With no mail and no public site
    this is a laptop, and only a browser on it is being notified."""
    if address := real_address(email_from):
        return f"mailto:{address}"
    # The site alone: the signing library refuses a subject with a path.
    return public_url if re.fullmatch(r"https://[\w-]+(\.[\w-]+)+", public_url) else "mailto:alerts@localhost"


VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT") or push_subject(EMAIL_FROM, PUBLIC_APP_URL)
GEOCODER_CONTACT = (os.environ.get("ANNRAKSHAK_GEOCODER_CONTACT")
                    or real_address(VAPID_SUBJECT.removeprefix("mailto:")) or PROJECT_URL).strip()
"""Who a geocoding service should write to about our traffic (app/geo.py).

OpenStreetMap's Nominatim asks every application to say who it is and how to
reach it, and bans the ones it cannot reach before it bans the ones it can.
Defaults to the address push services have for the same reason, and on a server
with none to the project's own page, which anyone can write to."""
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND") or ("smtp" if SMTP_HOST else "outbox")
"""'smtp' sends; 'outbox' writes .eml files to DATA_DIR/outbox (dev and tests)."""

# --- SMS: sign-in codes, alerts and replies for farmers (app/sms.py) -------
#
# Most smallholders have a mobile number and no email, and many have no
# smartphone to run the app on. SMS is the one channel that reaches all of
# them, so it carries the sign-in code for a farmer's mobile number and the
# three moments that matter most: a weather warning, the expert's answer, and
# the day-four question about whether the treatment worked.

SMS_BACKEND = (os.environ.get("SMS_BACKEND") or "off").strip().lower()
"""'off' (the default), 'outbox', 'msg91' or 'twilio'.

  off     no SMS at all: codes go by email, alerts by the app, push and email.
  outbox  writes each message as a file under DATA_DIR/sms-outbox, the way the
          email outbox does. For a laptop; nothing leaves the machine, and
          production refuses to start on it.
  msg91   MSG91's Flow API. Indian SMS legally needs a DLT-registered sender ID
          (header) and a DLT-registered template for every message, so each
          kind of message names its template id below.
  twilio  Twilio's Messages API, for a deployment outside India or a trial.

Off by default rather than outbox, unlike email, because a farmer who signs in
with a mobile number on a laptop would otherwise have their code written to a
file nobody is looking at."""
SMS_BACKENDS = ("off", "outbox", "msg91", "twilio")

SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "").strip()
"""The six-letter DLT header the farmer sees as the sender (e.g. ANRKSK)."""

MSG91_AUTH_KEY = os.environ.get("MSG91_AUTH_KEY", "").strip()
MSG91_FLOW_URL = "https://control.msg91.com/api/v5/flow"
MSG91_TEMPLATES = {
    "otp": os.environ.get("MSG91_TEMPLATE_OTP", "").strip(),
    "warning": os.environ.get("MSG91_TEMPLATE_WARNING", "").strip(),
    "verdict": os.environ.get("MSG91_TEMPLATE_VERDICT", "").strip(),
    "followup": os.environ.get("MSG91_TEMPLATE_FOLLOWUP", "").strip(),
    "reply": os.environ.get("MSG91_TEMPLATE_REPLY", "").strip(),
}
"""The older setup: one MSG91 Flow template per kind of message. Still read,
as the English template for the two messages with a single shape — a code
and a weather warning — so a deployment registered that way keeps working.
Everything else goes through MSG91_DLT_TEMPLATES below: a DLT template is
fixed wording with short slots, and one template per kind cannot be both a
verdict that found a disease and one that found nothing, or Marathi and
English. Missing templates are found at start-up (sms_problems), not by a
farmer who never got a code."""


def _dlt_templates() -> dict[str, str]:
    raw = os.environ.get("MSG91_DLT_TEMPLATES", "").strip()
    try:
        found = json.loads(raw) if raw else {}
    except ValueError:
        found = {}
    return {str(k): str(v).strip() for k, v in found.items() if str(v).strip()} if isinstance(found, dict) else {}


MSG91_DLT_TEMPLATES = _dlt_templates()
"""One MSG91 Flow template per message and language, as JSON:
{"warning:mr": "<id>", "verdict:hi": "<id>", ...}. The names and their fixed
wording are in sms.DLT — register exactly that wording on DLT, with each
{slot} as a {#var#}. Per language, because a DLT template is fixed text: one
template cannot be English for one farmer and Marathi for the next."""

MSG91_DLR_SECRET = os.environ.get("MSG91_DLR_SECRET", "").strip()
"""The last segment of the delivery-report URL registered with MSG91
(/api/sms/report/<secret>). Without it MSG91 still sends, but 'sent' means
only that MSG91 took the message, not that a phone got it."""

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
TWILIO_FROM = os.environ.get("TWILIO_FROM", "").strip()
"""A Twilio number in E.164 (+1...) or a Messaging Service SID (MG...)."""

SMS_INBOUND_SECRET = os.environ.get("SMS_INBOUND_SECRET", "").strip()
"""The shared secret a provider's inbound callback must carry: as the
X-AnnRakshak-Secret header, or — for a provider that cannot send headers — as
the callback URL's last segment, /api/sms/inbound/<secret>. Never as a query
parameter (?key=), which access logs write down and which is refused.
Twilio's callbacks are checked by their own signature (TWILIO_AUTH_TOKEN)
instead. Without either, /api/sms/inbound refuses everything, and the
follow-up SMS asks the farmer to answer in the app rather than inviting a
reply nobody will read."""

SMS_TIMEOUT_S = 8.0
"""A provider that has not answered in this long has not sent the message.
Short, because a sign-in code is waited for by a person holding a phone."""

SMS_MAX_PARTS = 2
"""Longest message, in SMS segments. One segment is 160 Latin characters or 70
in an Indian script; a farmer's alert is trimmed to fit two, because three is a
message that arrives in pieces on an old handset and costs three times over."""

SMS_MAX_PER_NUMBER_PER_HOUR = 8
"""Every message to one number, of every kind, in an hour. The backstop under
every other limit: whatever goes wrong upstream — a loop, a retry storm, a
stranger texting the inbound number over and over — one phone is never
flooded and the bill never runs away."""

MAX_ALERT_SMS_PER_PERSON_PER_DAY = 3
"""Alert messages (warnings, verdicts, follow-up questions) to one farmer in a
day, across all their fields. Each costs money and each interrupts somebody;
three is a bad day, and a farmer with three plots does not have three times
the patience."""

SMS_RETRIES = 3
"""Failed attempts at one message before it is given up on. A provider that is
down for an hour should not lose a warning; one that refuses a message for
good should not be asked every half hour for ever."""

FOLLOWUP_DUE_DAYS = 4

# --- How long one officer may hold a case ---------------------------------

CASE_RESPONSE_HOURS = 8
"""The clock on one desk, in office hours (OFFICE_HOURS): about one working
day. The district's promise to the farmer is 24 hours
(office.SLA_HOURS); this is the share of it any one officer gets before the
case moves on by itself. Three desks still fit inside the promise, which is
where MAX_CASE_HANDOVERS comes from."""

OFFICE_HOURS = (9, 18)
"""The hours [start, end) of an office day, IST, that a desk's clock runs in.
On a wall clock a case escalated at 6 pm moved on at 2 am, and the officer it
left was recorded as having let it lapse while asleep."""
OFFICE_DAYS_OFF = (6,)
"""Weekdays (Monday 0) the clock does not run: Sunday."""
HANDOVER_WARNING_MINUTES = 60
"""How long before a case moves on that its holder is told it is about to."""

MAX_CASE_HANDOVERS = 3
"""After this many desks have let the clock run out, the case stops being
passed around and waits for a supervisor. A case nobody will answer is a
staffing problem, and circulating it forever hides that."""

assert CASE_RESPONSE_HOURS * MAX_CASE_HANDOVERS <= 24, \
    "a case must not be able to outlive the district's own 24-hour promise"

# --- A person checks a sample of what the AI advised on its own -----------

AI_AUDIT_RATE = float(os.environ.get("ANNRAKSHAK_AI_AUDIT_RATE", "0.05"))
"""The share of the model's own confident advice that is also put in front of
an officer. Two photos in three are advised with no person involved, so
without this "expert validation" only ever covered what the model was unsure
of, and a confidently wrong answer was found out by the farmer at the day-4
follow-up. One in twenty is enough to measure the model's field agreement
week by week without crowding the queue a farmer is waiting in."""

AI_AUDIT_RATE_UNPROVEN = float(os.environ.get("ANNRAKSHAK_AI_AUDIT_RATE_UNPROVEN", "0.10"))
"""Double the sample where the model has the least field record: a label this
district's officers have confirmed fewer than AI_AUDIT_PROVEN times. A new
class, or a district the app has just reached, is where it is most likely to
be wrong and least likely that anybody would know."""

AI_AUDIT_PROVEN = 5
AI_AUDIT_RESPONSE_HOURS = 16
"""An audit is nobody's emergency: the farmer already has advice. Its desk
clock is longer, so it never pushes a farmer who is actually waiting off a
desk, and it never counts against the 24-hour promise. In office hours, like
CASE_RESPONSE_HOURS: two working days."""


# --------------------------------------------------------------------------
# Field devices (traps and sensors that post by themselves)
# --------------------------------------------------------------------------

MAX_DEVICES_PER_FARM = int(os.environ.get("ANNRAKSHAK_MAX_DEVICES_PER_FARM") or 8)
"""Live credentials one field may hold. A field has a handful of traps and one
weather station; a hundred tokens on one farm is a mistake or an attack."""

DEVICE_QUIET_HOURS = int(os.environ.get("ANNRAKSHAK_DEVICE_QUIET_HOURS") or 48)
"""After this long without a post a device is shown as gone quiet. Two days,
because a trap counter speaks once a night and may miss one."""

MAX_DEVICE_POSTS_PER_HOUR = int(os.environ.get("ANNRAKSHAK_DEVICE_POSTS_PER_HOUR") or 120)
"""Per device. A trap is read once a night and a probe hourly, so this is
generous by a factor of ten and still stops a stuck firmware loop from filling
the district's database overnight."""

MAX_SENSOR_DAYS_PER_POST = int(os.environ.get("ANNRAKSHAK_SENSOR_DAYS_PER_POST") or 31)
"""Daily summaries one request may carry. A device that lost signal for a month
catches up in one post; an unbounded list was one request that could hold a
million rows, each of them a separate SELECT."""


# --------------------------------------------------------------------------
# What production must not start without
# --------------------------------------------------------------------------

def start_checks() -> list[str]:
    """Everything that is fine on a laptop and wrong in front of farmers.

    Called from the app's lifespan. A laptop gets warnings it can ignore; a
    process that says it is production refuses to start, because every item
    here is something a farmer or an officer would pay for: a stranger signing
    in as a demo officer and reading real cases, a session cookie travelling
    over plain HTTP, a database that disappears with the container.
    """
    problems = []
    if DEMO_LOGIN:
        problems.append("ANNRAKSHAK_DEMO_LOGIN is on: anyone can sign in as a demo farmer or officer")
    if EXPERT_AUTO_VERIFY:
        problems.append("ANNRAKSHAK_EXPERT_AUTO_VERIFY is on: an officer verifies themselves, takes a "
                        "supervisor's rank from their own sign-up form, and may read any farmer's case")
    if not COOKIE_SECURE:
        problems.append("ANNRAKSHAK_COOKIE_SECURE is off: the session cookie will travel over plain HTTP")
    if DB_URL.startswith("sqlite"):
        problems.append("the database is SQLite: set ANNRAKSHAK_DB_URL to Postgres for more than one worker")
    if PUBLIC_APP_URL.startswith("http://localhost"):
        problems.append("ANNRAKSHAK_PUBLIC_URL is still localhost: links in emails and notifications "
                        "will not reach anyone")
    if EMAIL_BACKEND == "outbox":
        problems.append("EMAIL_BACKEND is 'outbox': sign-in codes are written to a file, not sent")
    if not AUTH_ENFORCE:
        # Kept only so the oldest flow tests can run without signing in. In
        # front of farmers it opens every farm, case and photograph to anyone.
        problems.append("ANNRAKSHAK_AUTH is off: every farm, case and photograph is open to anyone "
                        "without signing in")
    if not TRUST_PROXY_SET:
        # Production runs behind a TLS proxy (the camera needs HTTPS). Not
        # saying how many proxies there are leaves every per-IP limit counting
        # the proxy, so one caller's sign-in codes use up everyone's.
        problems.append("ANNRAKSHAK_TRUST_PROXY is not set: say how many proxies stand in front "
                        "(1 for the usual TLS proxy, 0 for none), or every per-IP limit counts "
                        "the whole state as one caller")
    if TURNSTILE_SECRET in TURNSTILE_TEST_SECRETS:
        # The quiet one. Leaving the box off is a decision somebody made;
        # leaving Cloudflare's test secret in place looks exactly like having
        # it on — a real widget, a real round trip to Cloudflare, a real tick
        # — while the answer was settled before anyone asked. Sign-up is where
        # the officer accounts are made, so an open door here is an open door
        # to the district's cases.
        problems.append("TURNSTILE_SECRET is one of Cloudflare's test keys: the box on sign-in "
                        "is shown and answered but refuses nobody")
    if not REDIS_URL:
        # The watcher's one-at-a-time lease, the per-IP limits on sign-in
        # codes and an alert reaching a tab another container holds all live
        # in Redis. Without it each container is its own leader and its own
        # limit, and a second one sends every alert, push and SMS twice.
        problems.append("REDIS_URL is not set: with more than one container every alert goes out from "
                        "each of them, and every rate limit counts per container")
    if not VAPID_PRIVATE_KEY:
        # Generated into DATA_DIR otherwise: one key per container (and a new
        # one with every lost volume), so phones subscribed through one are
        # refused by the push service when another sends, and dropped after
        # five refusals. python -m app.admin vapid-key makes one.
        problems.append("VAPID_PRIVATE_KEY is not set: each container signs phone notifications with its "
                        "own key and phones subscribed through another stop hearing (python -m app.admin "
                        "vapid-key makes one)")
    problems += sms_problems()
    return problems


def start_notes() -> list[str]:
    """Choices worth saying out loud at start-up that are not wrong in
    themselves, so production starts anyway."""
    notes = []
    if SMS_BACKEND == "off":
        notes.append("SMS_BACKEND is 'off': a farmer with no smartphone and no email gets no warning, no "
                     "expert answer and no follow-up question, and signs in by email only. For a demo set "
                     "SMS_BACKEND=outbox (messages are written to DATA_DIR/sms-outbox and shown on the "
                     "officer's Today page); for farmers, msg91 with DLT templates (see .env.example)")
    return notes


def sms_problems() -> list[str]:
    """What is wrong with the SMS settings, if anything.

    'off' is a decision and says nothing. Everything else here is a farmer
    waiting for a code that is never coming: an outbox file, a provider with
    no key, or an Indian provider with no DLT template for a kind of message,
    which the operator drops without telling anyone."""
    if SMS_BACKEND == "off":
        return []
    if SMS_BACKEND not in SMS_BACKENDS:
        return [f"SMS_BACKEND is {SMS_BACKEND!r}: it must be one of {', '.join(SMS_BACKENDS)}"]
    if SMS_BACKEND == "outbox":
        return ["SMS_BACKEND is 'outbox': sign-in codes and alerts by SMS are written to a file, not sent"]
    missing: list[str] = []
    if SMS_BACKEND == "msg91":
        if not MSG91_AUTH_KEY:
            missing.append("MSG91_AUTH_KEY")
        if not SMS_SENDER_ID:
            missing.append("SMS_SENDER_ID")
        from app import sms  # the message names live with their wording; sms reads this module first
        missing += [f"MSG91_DLT_TEMPLATES[{name}:en]" for name in sms.DLT if not sms.template_id(name, "en")]
    elif SMS_BACKEND == "twilio":
        missing += [name for name, value in (("TWILIO_ACCOUNT_SID", TWILIO_ACCOUNT_SID),
                                             ("TWILIO_AUTH_TOKEN", TWILIO_AUTH_TOKEN),
                                             ("TWILIO_FROM", TWILIO_FROM)) if not value]
    if missing:
        return [f"SMS_BACKEND is {SMS_BACKEND!r} but {', '.join(missing)} "
                f"{'is' if len(missing) == 1 else 'are'} not set: those messages would never be sent"]
    return []
