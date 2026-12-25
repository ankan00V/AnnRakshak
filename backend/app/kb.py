# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Knowledge base: crops, targets, advisories, Doubt Doctor cues, risk rules,
pesticide registry, and the ICAR technologies linked to them. Loaded once and validated as a whole — a KB with one bad
entry is refused entirely, because a partially loaded KB silently drops advice
and nothing downstream would notice.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from app.config import KB_DIR
from app.distance import haversine_km
from app.i18n import AUTHORED, lookup, lookup_reviewed
from app import clock

LANGS = ("en", "hi", "mr")
KVK_PREFIX = {"en": "Krishi Vigyan Kendra", "hi": "कृषि विज्ञान केंद्र", "mr": "कृषी विज्ञान केंद्र"}
"""Every farm-science centre is "Krishi Vigyan Kendra, <place>", so the words
are authored here and the directory carries only the place name."""
LAB_KINDS = ("kvk", "sau", "icar")
TIER_ORDER = {"cultural": 0, "biological": 1, "chemical": 2}
MIN_TASKS = 2
TECH_TYPES = ("biocontrol", "variety", "practice", "monitoring", "app", "reference")
TECH_AUDIENCES = ("farmer", "official")
TARGET_KINDS = ("disease", "virus", "pest", "deficiency", "disorder")
"""Every kind of problem a target can be. The spray check answers each one
(app.engine.labelcheck.CLASS_FITS); a kind it did not know crashed it."""


class KBError(ValueError):
    pass


def tr(text: dict | str | None, lang: str) -> str:
    """Pick a language. Authored languages come from the dict; the machine-
    translated ones from the reviewed translation memory (app.i18n), keyed by
    the English. English is the only fallback — never another language's text
    silently mislabelled."""
    if text is None:
        return ""
    if isinstance(text, str):
        return text
    if text.get(lang):
        return text[lang]
    en = text.get("en", "")
    if lang not in AUTHORED and isinstance(en, str):
        return lookup(en, lang) or en
    return en


def tr_reviewed(text: dict, lang: str) -> str:
    """tr() for safety-critical text: an authored language from the dict, a
    machine-translated one only after a native speaker approved it, otherwise
    the English."""
    if text.get(lang):
        return text[lang]
    en = text.get("en", "")
    return (lookup_reviewed(en, lang) or en) if lang not in AUTHORED else en


def trl(texts: dict | None, lang: str) -> list[str]:
    """tr() for per-language lists (inspection tasks, what-to-do steps)."""
    if not texts:
        return []
    if texts.get(lang):
        return list(texts[lang])
    en = list(texts.get("en", []))
    if lang not in AUTHORED:
        return [lookup(x, lang) or x for x in en]
    return en


@dataclass
class KB:
    crops: dict
    targets: dict[str, dict]
    advisories: dict[str, dict]
    cues: list[dict]
    rules: dict[str, dict]
    pesticides: dict[str, dict]
    institutes: dict[str, dict] = field(default_factory=dict)
    technologies: list[dict] = field(default_factory=list)
    agromet: dict = field(default_factory=dict)
    homemade: dict = field(default_factory=dict)
    registrations: dict = field(default_factory=dict)
    reference_photos: dict = field(default_factory=dict)
    """target -> {path under data/processed, name, licence, url}: the picture
    beside a field check, from licensed sets only (kb/reference_photos.json)."""
    """ingredient -> [{crop, targets, register_says, source, line}]: where the
    CIB&RC major-uses lists register each product (kb/registrations.json)."""
    clinics: dict = field(default_factory=dict)
    """The plant-clinic directory a sample is referred to, and the sampling
    steps the farmer is given with the referral (kb/plant_clinics.json)."""
    _cue_index: dict[frozenset, dict] = field(default_factory=dict)

    # --- lookups ---------------------------------------------------------

    def cue_for(self, a: str, b: str) -> dict | None:
        return self._cue_index.get(frozenset((a, b)))

    # --- plant clinics ---------------------------------------------------

    def lab(self, lab_id: str) -> dict | None:
        for lab in self.clinics.get("labs", []):
            if lab["id"] == lab_id:
                return lab
        return None

    def lab_name(self, lab: dict, lang: str) -> str:
        """What the place is called, for a farmer. A KVK is named by its place,
        so "Krishi Vigyan Kendra" is authored once rather than thirty-one
        times; anything that is not one carries its own name."""
        if lab.get("place"):
            return f"{tr(KVK_PREFIX, lang)}, {tr(lab['place'], lang)}"
        return tr(lab.get("name"), lang)

    def lab_view(self, lab: dict, lang: str, *, district: str | None = None) -> dict:
        """One lab as a farmer or an officer reads it, and why it is offered."""
        uni = self.clinics.get("universities", {}).get(lab.get("university") or "")
        return {
            "id": lab["id"],
            "kind": lab["kind"],
            "name": self.lab_name(lab, lang),
            "district": lab["district"],
            "address": lab.get("address"),
            "phone": lab.get("phone"),
            "email": lab.get("email"),
            "source": lab["source"],
            # The university behind a KVK is the number to ring when the centre
            # itself has published none. A referral nobody can be reached at is
            # not a referral, and inventing the missing number is worse.
            "university": {"name": tr(uni["name"], lang), "phone": uni.get("phone"),
                           "email": uni.get("email"), "address": uni.get("address")} if uni else None,
            "in_district": district is not None and lab["district"] == district,
        }

    def labs_for(self, district: str | None, crop: str | None = None,
                 at: tuple[float, float] | None = None) -> list[dict]:
        """The labs to offer, nearest first.

        The farmer's own district comes first, then the rest of the
        jurisdiction of the university that covers it — the office the sample
        would travel to anyway — then everybody else. Inside the last two the
        order is by distance between district towns, because that is the bus
        journey; sorting them by name sent a rice farmer in Ratnagiri to the
        cotton institute in Nagpur, at the other end of the state.

        An institute that lists the crops it works on goes last for any other
        crop, even in its own district: it is not a place to carry a rice leaf
        merely because it is close. `at` is the field itself, for a district
        this directory holds no town for.
        """
        unis = self.clinics.get("universities", {})
        towns = self.clinics.get("district_towns", {})
        mine = next((key for key, u in unis.items() if district in u.get("districts", [])), None)
        home = towns.get(district or "")
        origin = (home["lat"], home["lon"]) if home else at

        def rank(lab: dict) -> tuple[int, float, int, str]:
            if crop and lab.get("crops") and crop not in lab["crops"]:
                tier = 3
            elif district and lab["district"] == district:
                tier = 0
            elif mine and lab.get("university") == mine:
                tier = 1
            else:
                tier = 2
            town = towns.get(lab["district"])
            km = haversine_km(*origin, town["lat"], town["lon"]) if origin and town else 0.0
            # At the same distance, a centre that publishes its own telephone
            # comes first: the farmer can ring and ask before travelling.
            return tier, km, 0 if lab.get("phone") else 1, lab["id"]

        return sorted(self.clinics.get("labs", []), key=rank)

    def suggested_lab(self, district: str | None, crop: str | None = None,
                      at: tuple[float, float] | None = None) -> dict | None:
        """The one the officer is offered first for this field."""
        labs = self.labs_for(district, crop, at)
        return labs[0] if labs else None

    def sampling_steps(self, target_kind: str | None, lang: str) -> list[str]:
        """How to cut, pack and carry the sample. An insect gets two steps more:
        a caterpillar sent in a polythene bag arrives as a smear."""
        sampling = self.clinics.get("sampling", {})
        steps = trl(sampling.get("steps"), lang)
        if target_kind == "pest":
            steps += trl(sampling.get("insect_steps"), lang)
        return steps

    def nursery_days(self, crop: str, state: str | None = None) -> int:
        """How long this crop sits in the nursery before it is planted out.

        Regional. Maharashtra transplants medium-duration kharif rice at 21 to
        25 days (ICAR); the Cauvery delta transplants samba with older
        seedlings, and 319 plots there measure a median of 31. A state we have
        not been shown gets the default."""
        c = self.crops[crop]
        return int((c.get("nursery_days_by_state") or {}).get(state or "", c.get("nursery_days", 0)))

    def seed_rate(self, crop: str, state: str | None = None) -> dict | None:
        """The seed an acre is sown with, for working out a whole field's seed
        treatment: {"amount", "source"}.

        Regional, like the nursery. A state's own university rate wins (VNMKV
        Parbhani's 65 kg a hectare of soybean, for Maharashtra); a state we hold
        no rate for gets the default, whose `basis` says where it comes from and
        why it stands in."""
        c = self.crops.get(crop) or {}
        return (c.get("seed_kg_per_acre_by_state") or {}).get(state or "") or c.get("seed_kg_per_acre")

    def sown_on(self, crop: str, given: date, date_basis: str | None = None,
                state: str | None = None) -> date:
        """The date the growth clock starts from.

        Every stage window is counted from sowing. Rice is transplanted, and the
        date a rice farmer remembers is the transplanting (लावणी), weeks after
        the seed went into the nursery bed — a whole stage. If that is the date
        we were given, those weeks are added back, as many as that state's
        nursery actually takes."""
        if date_basis == "transplanted":
            return given - timedelta(days=self.nursery_days(crop, state))
        return given

    def stage_of(self, farm, today: date | None = None) -> tuple[str, int]:
        """The stage and days-after-sowing of a farm, from the date it gave us."""
        return self.stage_for(farm.crop, farm.sowing_date, today,
                              getattr(farm, "date_basis", None), getattr(farm, "state", None))

    def stage_for(self, crop: str, sowing: date, today: date | None = None,
                  date_basis: str | None = None, state: str | None = None) -> tuple[str, int]:
        das = ((today or clock.today()) - self.sown_on(crop, sowing, date_basis, state)).days
        stages = self.crops[crop]["stages"]
        nursery = self.nursery_days(crop, state)
        for i, s in enumerate(stages):
            lo, hi = s["das"]
            # A transplanted crop leaves the nursery the day it is planted
            # out, which is that state's nursery length, not the calendar's
            # default: the Cauvery delta's 31-day seedlings are not in
            # tillering at day 22.
            if nursery and i == 0:
                hi = nursery
            elif nursery and i == 1:
                lo = nursery + 1
            if lo <= das <= hi:
                return s["key"], das
        return (stages[0]["key"] if das < 0 else stages[-1]["key"]), das

    def season_ends(self, crop: str) -> int:
        """The day a standing crop is taken to be finished when nobody says so.

        Not the last stage's upper bound: that is an open sentinel (400) meant
        to catch anything past maturity, so reading a season end off it meant a
        field was only ever flagged after more than a year — by which time it
        had been gaining a day every morning the whole time."""
        return int(self.crops[crop]["season_ends_das"])

    def stage_name(self, crop: str, key: str, lang: str) -> str:
        for s in self.crops[crop]["stages"]:
            if s["key"] == key:
                return tr(s["names"], lang)
        return key

    def target_view(self, target_id: str, lang: str) -> dict:
        t = self.targets[target_id]
        return {
            "id": target_id,
            "crop": t["crop"],
            "kind": t["kind"],
            "tier": t["tier"],
            "name": tr(t["names"], lang),
            "signature": tr(t["signature"], lang),
            "agent": t.get("agent"),
            # The EPPO code is the identifier that does not move. A scientific
            # name does: this knowledge base says Magnaporthe oryzae and EPPO
            # now says Pyricularia oryzae, and the code PYRIOR means the same
            # organism under either. It is what links a diagnosis to pesticide
            # registrations and to any other service that speaks EPPO. Absent
            # for the few targets whose cause is a complex or not an organism.
            "eppo": t.get("eppo"),
            "trap_etl": (self.rules.get(target_id, {}).get("trap") or {}).get("etl_per_trap_night"),
            # Which kind of trap rule this pest has, if any: "night" (an action
            # level per trap per night), "week" (per trap per week), or
            # "arrival" (any catch means scout now).
            "trap": _trap_view(self.rules.get(target_id, {}).get("trap")),
        }

    def match_pesticide(self, query: str) -> str | None:
        return self.pesticide_match(query)[0]

    def pesticide_match(self, query: str) -> tuple[str | None, int]:
        """The product a farmer named, and how much of what they typed it
        matched (the length of the name found; the whole query for an exact
        name; 0 when only the query was found inside a longer name)."""
        return _best_match(query, {pid: [p["name"], *p.get("aliases", [])] for pid, p in self.pesticides.items()},
                           ids=True)

    def pesticide_candidates(self, query: str) -> tuple[list[str], int]:
        """Every product the farmer's words could mean, the best match first,
        and how much of what they typed was matched (as pesticide_match).

        A farmer types the name they remember from the packet: "Trichoderma",
        not "Trichoderma harzianum 2% WP". That word is an alias of the viride
        1% WP and the start of the harzianum 2% WP's name; the first in file
        order won, and the check told a farmer whose card says to coat maize
        seed with harzianum not to use Trichoderma on maize at all. When what
        they typed is a name we hold for one product and also the start of
        others' names, every product of the same class whose name begins with
        those words is a candidate, and the check answers for the one the
        register supports best here, naming it.

        Never a candidate: a mixture ("A + B"), since typing one of its actives
        does not mean the other; a product of another class; and anything for
        a word that is no product's name at all. "Copper" is the start of
        copper oxychloride and of copper hydroxide, two different chemicals,
        and "ha" is inside "Acephate": neither names a product, so neither
        picks one for the farmer."""
        best, matched = self.pesticide_match(query)
        if best is None:
            return [], 0
        q = " ".join(query.strip().lower().split())

        def names(pid: str) -> list[str]:
            return [self.pesticides[pid]["name"], *self.pesticides[pid].get("aliases", [])]

        out = [best]
        if matched == len(query.strip()) and q not in self.pesticides \
                and any(" ".join(n.lower().split()) == q for n in names(best)):
            cls = self.pesticides[best]["class"]
            for pid, p in self.pesticides.items():
                if pid not in out and not pid.startswith("_") and "+" not in p["name"] \
                        and p["class"] == cls and any(_begins_with(n, q) for n in names(pid)):
                    out.append(pid)
        return out, matched

    def homemade_match(self, query: str) -> tuple[str | None, int]:
        """A preparation made at home that the farmer named ("neem oil",
        "निंबोळी अर्क"), scored as pesticide_match is. Neem oil from the
        kitchen or the kolhu is not the registered 1500 ppm EC, and checking
        it as that product vetoed the neem oil spray our own advice gives."""
        return _best_match(query, {pid: [*(p.get("name") or {}).values(), *p.get("aliases", [])]
                                   for pid, p in self.homemade.items() if not pid.startswith("_")})

    def technologies_for(
        self, *, target: str | None = None, crop: str | None = None, audience: str | None = None
    ) -> list[dict]:
        """ICAR technologies linked to a target (or, with crop only, to the crop).
        audience='farmer' leaves out items meant for officials."""
        out = []
        for t in self.technologies:
            if target is not None and target not in t["targets"]:
                continue
            if crop is not None and crop not in t["crops"]:
                continue
            if audience == "farmer" and t["audience"] != "farmer":
                continue
            out.append(t)
        return out

    def tech_view(self, t: dict, lang: str) -> dict:
        inst = self.institutes[t["institute"]]
        view = {
            "id": t["id"],
            "type": t["type"],
            "audience": t["audience"],
            "short": t["short"],
            "source_name": t["source_name"],
            "summary": tr(t["summary"], lang),
            "claim": tr(t.get("claim"), lang) or None,
            "supply": tr(t.get("supply"), lang) or None,
            "link_reason": tr(t.get("link_reason"), lang) or None,
            "lead_time_days": t.get("lead_time_days"),
            # The numbers the office's indent computes from, restated from the
            # entry's own text (see the file's _source.structured).
            "pack": t.get("pack"),
            "dose": t.get("dose"),
            "lead_time_above": t.get("lead_time_above"),
            "purchasable": t.get("purchasable", True),
            "crops": t["crops"],
            "targets": t["targets"],
            "institute": {"id": t["institute"], **inst},
        }
        return view

    def registered_uses(self, ingredient: str) -> list[tuple[str, str]]:
        """(crop, target) pairs this product is registered for: every entry of
        the CIB&RC register (kb/registrations.json), and every place our own
        advice sprays it. Our advice alone named two or three products a
        problem, so carbendazim on rice blast — on the register at 250-500
        g/ha — was told "Do not spray this".

        A seed treatment in our advice is not a spray use: the spray check is
        asked about a product a farmer is about to spray on a standing crop
        (seed_uses)."""
        out = []
        for tid, adv in self.advisories.items():
            for rung in [*adv["ladder"], *adv.get("organic", [])]:
                if rung.get("use") in SEED_USES:
                    continue
                if rung.get("ingredient") == ingredient and (self.targets[tid]["crop"], tid) not in out:
                    out.append((self.targets[tid]["crop"], tid))
        for reg in self.registrations.get(ingredient, []):
            if reg.get("use") in SEED_USES:
                continue
            for tid in reg["targets"]:
                if (reg["crop"], tid) not in out:
                    out.append((reg["crop"], tid))
        return out

    def seed_uses(self, ingredient: str) -> list[tuple[str, str]]:
        """(crop, target) pairs our advice uses this product on as a seed or
        seedling treatment, before sowing or transplanting: a chemical seed
        rung, a registered organic seed or root-dip option, or a biological
        step naming the agent. The spray check says so, rather than "not
        listed for this crop" about the Trichoderma the same card tells the
        farmer to coat the seed with."""
        out = []
        for tid, adv in self.advisories.items():
            for rung in [*adv["ladder"], *adv.get("organic", [])]:
                named = rung.get("ingredients") or [rung.get("ingredient")]
                if rung.get("use") in SEED_USES and ingredient in named and (self.targets[tid]["crop"], tid) not in out:
                    out.append((self.targets[tid]["crop"], tid))
        for reg in self.registrations.get(ingredient, []):
            if reg.get("use") in SEED_USES:
                out += [(reg["crop"], tid) for tid in reg["targets"] if (reg["crop"], tid) not in out]
        return out

    def registered_crops(self, ingredient: str) -> set[str]:
        """Crops the register lists this product on at all, for any pest."""
        return {c for c, _ in self.registered_uses(ingredient)} | \
            {r["crop"] for r in self.registrations.get(ingredient, [])}


PESTICIDE_FAMILIES = {"pyrethroid", "neonicotinoid"}
"""The families an advice card can warn against by name (spray_cautions);
pesticides.json carries them per product (data/who_hazard.py)."""

def _trap_view(trap: dict | None) -> dict | None:
    if not trap:
        return None
    if trap.get("arrival"):
        return {"per": "arrival", "etl": None}
    if "etl_per_trap_week" in trap:
        return {"per": "week", "etl": trap["etl_per_trap_week"]}
    # A nightly level fires only after a run of nights at or above it
    # (risk.score_traps). The form says how many, or a farmer who records one
    # bad night is told "Recorded" after being told a catch at the level alerts.
    return {"per": "night", "etl": trap.get("etl_per_trap_night"), "nights": trap.get("nights", 1)}


SEED_USES = ("seed", "root_dip")
"""Uses that happen before the crop is in the field: coating the seed, dipping
the seedlings' roots. Not sprays."""


def _begins_with(name: str, words: str) -> bool:
    """`name` starts with the whole words `words`: "trichoderma" begins
    "Trichoderma harzianum 2% WP", not "Trichodermax"."""
    n = " ".join(name.lower().split())
    if not n.startswith(words):
        return False
    rest = n[len(words):]
    # A Devanagari vowel sign is a mark, not a letter, but it is still inside
    # the word: "ट्राइकोडर्मा" is not a whole word of "ट्राइकोडर्माx" either.
    return not rest or unicodedata.category(rest[0])[0] not in "LMN"


def _best_match(query: str, names_by_id: dict[str, list[str]], ids: bool = False) -> tuple[str | None, int]:
    """The most specific name wins. "Copper hydroxide 53.8% DF" contains
    "copper hydroxide", an alias of the 77% WP; the first match was the wrong
    product, registered for different uses, so the spray check refused a use
    the label allows. A name found inside the query is ranked by its length; a
    query found inside a name keeps file order."""
    q = query.strip().lower()
    if not q:
        return None, 0
    if ids and q in names_by_id:
        return q, len(q)
    best, best_len = None, -1
    for pid, raw in names_by_id.items():
        names = [n.lower() for n in raw if n]
        if q in names:
            return pid, len(q)
        within = [len(n) for n in names if n in q]
        if within and max(within) > best_len:
            best, best_len = pid, max(within)
        elif best is None and any(q in n for n in names):
            best, best_len = pid, 0
    return best, max(best_len, 0)


def _biological_errors(kb: KB, tid: str, adv: dict, r: dict) -> list[str]:
    """A biological step must say where it comes from, and a bio-pesticide it
    names must be one the spray check knows and that the card does not
    already give as a registered organic option.

    Thirty-one of thirty-eight biological steps had no source; several gave
    a product and a dose the same card's registered option contradicted
    (Pseudomonas 1% WP at 10 g a litre for blast, against 0.5% WP on the
    register), and the spray check told the farmer not to use others."""
    errors = []
    text = (r.get("action") or {}).get("en", "").lower()
    if not r.get("source") or r.get("backing") != "recommended":
        errors.append(f"advisory {tid}: a biological step has no source recommending it")
    named = r.get("ingredients") or []
    for ing in named:
        if not kb.pesticides.get(ing, {}).get("organic"):
            errors.append(f"advisory {tid}: biological step names {ing}, not an organic product")
    agents = {a.lower() for p in kb.pesticides.values() if p.get("kind") == "bio-agent"
              for a in (p["name"], *p.get("aliases", [])) if len(a) >= 5}
    if any(a in text for a in agents) and not named:
        errors.append(f"advisory {tid}: biological step names a bio-pesticide but not which product")
    if named and r.get("use") not in (*SEED_USES, "spray"):
        errors.append(f"advisory {tid}: biological step names a product but not how it is used")
    registered = {(o["ingredient"], o.get("use")) for o in adv.get("organic") or []}
    for ing in named:
        if (ing, r.get("use")) in registered:
            errors.append(f"advisory {tid}: biological step repeats the registered organic option {ing}")
    return errors


def _seed_rate_errors(cid: str, c: dict) -> list[str]:
    """Every seed rate says where it comes from, and the default says why it
    stands for the states that have none of their own.

    All three rates were Punjab's (PAU) while the app is Maharashtra's: a
    state's own rate goes under seed_kg_per_acre_by_state, and the default
    carries a `basis` naming what was looked for and not found."""
    errors = []
    default = c.get("seed_kg_per_acre")
    for where, rate in [("default", default), *(c.get("seed_kg_per_acre_by_state") or {}).items()]:
        if rate is None:
            continue
        if not rate.get("amount") or not rate.get("source"):
            errors.append(f"crop {cid}: the {where} seed rate has no amount or no source")
    if default and not default.get("basis"):
        errors.append(f"crop {cid}: the default seed rate does not say why it stands for every other state")
    return errors


def _citation_errors(tid: str, adv: dict) -> list[str]:
    """A citation points at the document it cites, not the institute's front page.

    86 of 96 citations were bare homepages (niphm.gov.in, cicr.org.in), which
    show no dose, threshold or practice. A homepage is allowed only with a
    `link_note` saying why: the site would not answer when the document's own
    address was looked for, so the reader knows it is still to be found."""
    errors = []
    for c in adv.get("citations") or []:
        if not (c.get("title") and c.get("publisher") and c.get("url")):
            errors.append(f"advisory {tid}: a citation lacks a title, publisher or url")
            continue
        path = c["url"].split("://", 1)[-1].partition("/")[2]
        if not path.strip("/") and not c.get("link_note"):
            errors.append(f"advisory {tid}: citation '{c['title']}' links a homepage, not the document")
    return errors


def _load(name: str, kb_dir: Path):
    return json.loads((kb_dir / name).read_text(encoding="utf-8"))


def _strip_notes(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def validate(kb: KB) -> list[str]:
    errors: list[str] = []
    crops = kb.crops

    for cid, c in crops.items():
        if c.get("nursery_days") and c["stages"][0]["das"][1] != c["nursery_days"]:
            errors.append(f"crop {cid}: the nursery stage does not end on nursery_days")
        errors += _seed_rate_errors(cid, c)

    for tid, t in kb.targets.items():
        if t["crop"] not in crops:
            errors.append(f"target {tid}: unknown crop {t['crop']}")
        if not tid.startswith(t["crop"] + "_"):
            errors.append(f"target {tid}: id must be namespaced by crop")
        if t["tier"] not in ("diagnosable", "inspection"):
            errors.append(f"target {tid}: bad tier {t['tier']}")
        if t.get("kind") not in TARGET_KINDS:
            errors.append(f"target {tid}: unknown kind {t.get('kind')}")
        if tid not in kb.advisories:
            errors.append(f"target {tid}: no advisory")
        if tid not in kb.rules:
            errors.append(f"target {tid}: no risk rule / inspection tasks")

    for tid, adv in kb.advisories.items():
        if tid not in kb.targets:
            errors.append(f"advisory {tid}: unknown target")
            continue
        ladder = adv.get("ladder") or []
        if not ladder:
            errors.append(f"advisory {tid}: empty ladder")
        order = [TIER_ORDER.get(r.get("tier"), -1) for r in ladder]
        if -1 in order:
            errors.append(f"advisory {tid}: unknown ladder tier")
        if order != sorted(order):
            errors.append(f"advisory {tid}: ladder is not cultural -> biological -> chemical")
        if order and order[0] == TIER_ORDER["chemical"]:
            errors.append(f"advisory {tid}: ladder leads with a chemical")
        for r in ladder:
            if r.get("backing") not in (None, "recommended"):
                errors.append(f"advisory {tid}: a ladder step has an unknown backing")
            if r.get("tier") == "biological":
                errors += _biological_errors(kb, tid, adv, r)
            if r.get("tier") == "chemical":
                ing = r.get("ingredient")
                if ing not in kb.pesticides:
                    errors.append(f"advisory {tid}: unknown ingredient {ing}")
                elif kb.pesticides[ing]["class"] == "herbicide":
                    errors.append(f"advisory {tid}: herbicide {ing} on a pest/disease ladder")
                elif "who_class" not in kb.pesticides[ing]:
                    errors.append(f"advisory {tid}: {ing} has no WHO hazard class recorded (data/who_hazard.py)")
                if r.get("dose_per_litre") is None and not r.get("dose_basis") and not r.get("per_kg_seed"):
                    errors.append(f"advisory {tid}: chemical rung {ing} has no dose")
                if r.get("use", "spray") not in ("spray", "seed"):
                    errors.append(f"advisory {tid}: chemical rung {ing} has an unknown use")
        for o in adv.get("organic", []):
            ing = o.get("ingredient")
            if not kb.pesticides.get(ing, {}).get("organic"):
                errors.append(f"advisory {tid}: organic option {ing} is not an organic product")
            if not (o.get("registration") or {}).get("source", "").startswith("CIB&RC"):
                errors.append(f"advisory {tid}: organic option {ing} has no registration")
            if o.get("use") not in ("spray", "seed", "root_dip", "dispenser"):
                errors.append(f"advisory {tid}: organic option {ing} has an unknown use")
            if not (o.get("dose_per_litre") or o.get("per_acre") or o.get("per_kg_seed")):
                errors.append(f"advisory {tid}: organic option {ing} has no dose")
        for h in adv.get("homemade", []):
            prep = h.get("prep")
            if prep not in kb.homemade:
                errors.append(f"advisory {tid}: homemade option {prep} is not a known preparation")
            known = kb.homemade.get(prep) or {}
            if not ((h.get("per_litre") or {}).get("amount") or h.get("dose") or known.get("dose")):
                errors.append(f"advisory {tid}: homemade option {prep} has no strength")
            if known.get("backing", "recommended") not in ("recommended", "natural_farming"):
                errors.append(f"advisory {tid}: homemade option {prep} has an unknown backing")
            if not h.get("source"):
                errors.append(f"advisory {tid}: homemade option {prep} has no source")
            if any(not (h.get("timing") or {}).get(lang) for lang in ("en", "hi", "mr")):
                errors.append(f"advisory {tid}: homemade option {prep} timing is not in en, hi and mr")
        for c in adv.get("spray_cautions") or []:
            if not set(c.get("families") or []) <= PESTICIDE_FAMILIES:
                errors.append(f"advisory {tid}: a spray caution names an unknown family")
            if c.get("avoid") not in [w.get("en") for w in adv.get("what_to_avoid") or []]:
                errors.append(f"advisory {tid}: a spray caution does not quote one of its what_to_avoid lines")
        if not adv.get("citations"):
            errors.append(f"advisory {tid}: no citation")
        errors += _citation_errors(tid, adv)
        if not adv.get("what_to_avoid"):
            errors.append(f"advisory {tid}: no what_to_avoid")

    for cue in kb.cues:
        a, b = cue["pair"]
        for x in (a, b):
            if x not in kb.targets:
                errors.append(f"cue {cue['id']}: unknown target {x}")
        if cue["yes_means"] not in cue["pair"]:
            errors.append(f"cue {cue['id']}: yes_means is not one of the pair")
        if kb.targets.get(a, {}).get("crop") != kb.targets.get(b, {}).get("crop"):
            errors.append(f"cue {cue['id']}: pair spans two crops")

    for tid, rule in kb.rules.items():
        if tid not in kb.targets:
            errors.append(f"rule {tid}: unknown target")
            continue
        crop = kb.targets[tid]["crop"]
        stage_keys = {s["key"] for s in crops[crop]["stages"]}
        for s in rule.get("stages", []):
            if s not in stage_keys:
                errors.append(f"rule {tid}: stage {s} is not a {crop} stage")
        tasks = rule.get("tasks", {})
        if len(tasks.get("en", [])) < MIN_TASKS:
            errors.append(f"rule {tid}: fewer than {MIN_TASKS} inspection tasks")
        for lang in ("hi", "mr"):
            if lang in tasks and len(tasks[lang]) != len(tasks["en"]):
                errors.append(f"rule {tid}: {lang} tasks do not match en")
        if not (rule.get("weather") or rule.get("phenology") or rule.get("trap")):
            errors.append(f"rule {tid}: no trigger (weather, phenology or trap)")
        trap = rule.get("trap")
        if trap:
            kinds = [k for k in ("etl_per_trap_night", "etl_per_trap_week", "arrival") if trap.get(k)]
            if len(kinds) != 1:
                errors.append(f"rule {tid}: a trap rule must be exactly one of a nightly level, a weekly level or arrival")
            elif kinds == ["etl_per_trap_night"] and not trap.get("nights"):
                errors.append(f"rule {tid}: a nightly trap level needs its number of nights")
            said = f"{rule.get('source', '')} {trap.get('source', '')}"
            for k in ("etl_per_trap_night", "etl_per_trap_week"):
                if k in trap and f"{trap[k]:g}" not in re.findall(r"\d+(?:\.\d+)?", said):
                    errors.append(f"rule {tid}: trap level {trap[k]} is in no source")
            if kinds == ["arrival"] and not trap.get("source"):
                errors.append(f"rule {tid}: an arrival trap rule needs a source")
        for n in rule_numbers_unstated(rule):
            errors.append(f"rule {tid}: {n} is in neither its source nor its basis")
        # A leaf-wetness threshold is a number that raises a farmer's warning a
        # level, so it does not get to be a plausible-looking guess: it has to
        # name the publication it was read from, like every other number here.
        wet = (rule.get("weather") or {}).get("leaf_wetness_min_h")
        if wet is not None:
            if not isinstance(wet, int | float) or not 1 <= wet <= 24:
                errors.append(f"rule {tid}: leaf_wetness_min_h {wet} is not an hour count")
            if not rule.get("leaf_wetness_source"):
                errors.append(f"rule {tid}: leaf_wetness_min_h with no leaf_wetness_source")

    for inst_id, inst in kb.institutes.items():
        if not inst.get("name") or not (inst.get("phone") or inst.get("email")):
            errors.append(f"institute {inst_id}: needs a name and a phone or email")
    seen: set[str] = set()
    for t in kb.technologies:
        tid = t.get("id", "?")
        if tid in seen:
            errors.append(f"technology {tid}: duplicate id")
        seen.add(tid)
        if t.get("institute") not in kb.institutes:
            errors.append(f"technology {tid}: unknown institute {t.get('institute')}")
        if t.get("type") not in TECH_TYPES:
            errors.append(f"technology {tid}: bad type {t.get('type')}")
        if t.get("audience") not in TECH_AUDIENCES:
            errors.append(f"technology {tid}: bad audience {t.get('audience')}")
        if not t.get("short"):
            errors.append(f"technology {tid}: no short label")
        if not t.get("source_name"):
            errors.append(f"technology {tid}: no source_name (provenance)")
        if not t.get("crops"):
            errors.append(f"technology {tid}: no crop")
        for c in t.get("crops", []):
            if c not in crops:
                errors.append(f"technology {tid}: unknown crop {c}")
        for x in t.get("targets", []):
            if x not in kb.targets:
                errors.append(f"technology {tid}: unknown target {x}")
            elif kb.targets[x]["crop"] not in t.get("crops", []):
                errors.append(f"technology {tid}: target {x} is not on one of its crops")
        dose = t.get("dose")
        if dose is not None and not (isinstance(dose.get("amount"), (int, float)) and dose["amount"] > 0
                                     and dose.get("per") == "ha" and int(dose.get("releases", 1)) >= 1
                                     and t.get("pack")):
            errors.append(f"technology {tid}: a dose is an amount of its pack per ha, with releases")
        needed = LANGS if t.get("audience") == "farmer" else ("en",)
        for key in ("summary", "claim", "supply", "link_reason"):
            text = t.get(key)
            if key == "summary" or text:
                for lang in needed:
                    if not (text or {}).get(lang):
                        errors.append(f"technology {tid}: {key} missing {lang}")

    errors += validate_agromet(kb)
    errors += validate_clinics(kb)
    for ing, regs in kb.registrations.items():
        if ing not in kb.pesticides:
            errors.append(f"registrations: {ing} is not in pesticides.json")
        for reg in regs:
            if reg.get("crop") not in crops:
                errors.append(f"registrations: {ing} names unknown crop {reg.get('crop')}")
            if not reg.get("source") or not reg.get("register_says"):
                errors.append(f"registrations: {ing} on {reg.get('crop')} has no source or register wording")
            for tid in reg.get("targets", []):
                if tid not in kb.targets or kb.targets[tid]["crop"] != reg.get("crop"):
                    errors.append(f"registrations: {ing} lists {tid}, not a {reg.get('crop')} target")
    return errors


RULE_NUMBERS = ("rh_min", "rh_max_cap", "t_min", "t_max", "rain_min", "rain_max", "rain_total_min")


def rule_numbers_unstated(rule: dict) -> list[str]:
    """The weather numbers a risk rule fires on that neither its source
    sentence nor its basis states. Sheath blight's rule fired at 90% humidity
    and 27 °C under a source that says 95% and 28–32 °C; an officer reading the
    explanation saw thresholds the cited literature does not give."""
    w = rule.get("weather") or {}
    said = set(re.findall(r"\d+(?:\.\d+)?", f"{rule.get('source', '')} {rule.get('basis', '')}"))
    return [f"{k} {w[k]}" for k in RULE_NUMBERS if k in w and f"{w[k]:g}" not in said]


def validate_clinics(kb: KB) -> list[str]:
    """The lab directory has to be reachable and sourced, or it is a list of
    places a farmer cannot get to.

    A lab is allowed to have no telephone of its own — several KVKs publish
    none, and a guessed number is worse than no number — but then it must hang
    off a university that does, because that is the number the referral shows
    instead. Every entry must say where it was read from: this is the one file
    in the knowledge base that sends a person on a bus journey."""
    c = kb.clinics
    if not c:
        return []
    errors: list[str] = []
    unis = c.get("universities", {})
    for key, u in unis.items():
        if not u.get("name", {}).get("en"):
            errors.append(f"clinic university {key}: no name")
        if not (u.get("phone") or u.get("email")):
            errors.append(f"clinic university {key}: no phone or email")
        if not u.get("districts"):
            errors.append(f"clinic university {key}: no jurisdiction")
        if not u.get("source"):
            errors.append(f"clinic university {key}: no source")
    towns = c.get("district_towns", {})
    seen: set[str] = set()
    for lab in c.get("labs", []):
        lid = lab.get("id", "?")
        if lab.get("district") and lab["district"] not in towns:
            # Without a town the lab sorts as though it were next door.
            errors.append(f"clinic {lid}: no district town for {lab['district']}, so it cannot be placed")
        if lid in seen:
            errors.append(f"clinic {lid}: duplicate id")
        seen.add(lid)
        if lab.get("kind") not in LAB_KINDS:
            errors.append(f"clinic {lid}: bad kind {lab.get('kind')}")
        if not lab.get("district"):
            errors.append(f"clinic {lid}: no district")
        if not lab.get("source"):
            errors.append(f"clinic {lid}: no source")
        uni = unis.get(lab.get("university") or "")
        if lab.get("university") and uni is None:
            errors.append(f"clinic {lid}: unknown university {lab.get('university')}")
        if not (lab.get("phone") or lab.get("email") or (uni or {}).get("phone")):
            errors.append(f"clinic {lid}: nobody can be reached — no phone, no email, no university behind it")
        names = lab.get("place") or lab.get("name") or {}
        for lang in LANGS:
            if not names.get(lang):
                errors.append(f"clinic {lid}: name missing {lang}")
        for crop in lab.get("crops", []):
            if crop not in kb.crops:
                errors.append(f"clinic {lid}: unknown crop {crop}")
    sampling = c.get("sampling", {})
    for key in ("steps", "insect_steps"):
        table = sampling.get(key, {})
        if not table.get("en"):
            errors.append(f"clinic sampling {key}: nothing to do")
        for lang in ("hi", "mr"):
            if len(table.get(lang, [])) != len(table.get("en", [])):
                errors.append(f"clinic sampling {key}: {lang} steps do not match en")
    return errors


AGROMET_SEVERITIES = ("warning", "advice", "info")
AGROMET_CATEGORIES = ("safety", "rain", "wind", "cold", "heat", "spray", "disease", "irrigation", "fog", "crop")


def _fields(text: str) -> set[str]:
    import string  # noqa: PLC0415

    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


def validate_agromet(kb: KB) -> list[str]:
    am = kb.agromet
    if not am:
        return []
    errors: list[str] = []
    for crop, table in am.get("kc", {}).items():
        if crop.startswith("_"):
            continue
        stages = {s["key"] for s in kb.crops.get(crop, {}).get("stages", [])}
        if crop not in kb.crops:
            errors.append(f"agromet kc: unknown crop {crop}")
        elif set(table) != stages:
            errors.append(f"agromet kc {crop}: stages {sorted(set(table) ^ stages)} do not match crops.json")
        if any(not (0.1 <= v <= 1.5) for v in table.values()):
            errors.append(f"agromet kc {crop}: a coefficient outside 0.1–1.5")
    for key in ("heat_sensitive_stages", "irrigation_stop_stages"):
        for crop, stages in am.get(key, {}).items():
            if crop.startswith("_"):
                continue
            known = {s["key"] for s in kb.crops.get(crop, {}).get("stages", [])}
            for st in stages:
                if st not in known:
                    errors.append(f"agromet {key}: {st} is not a {crop} stage")
    seen = set()
    for r in am.get("rules", []):
        rid = r.get("id", "?")
        if rid in seen:
            errors.append(f"agromet rule {rid}: duplicate id")
        seen.add(rid)
        if r.get("severity") not in AGROMET_SEVERITIES:
            errors.append(f"agromet rule {rid}: bad severity")
        if r.get("category") not in AGROMET_CATEGORIES:
            errors.append(f"agromet rule {rid}: bad category")
        if not r.get("source"):
            errors.append(f"agromet rule {rid}: no source")
        for part in ("title", "text"):
            en = _fields((r.get(part) or {}).get("en", ""))
            for lang in LANGS:
                text = (r.get(part) or {}).get(lang)
                if not text:
                    errors.append(f"agromet rule {rid}: {part} missing {lang}")
                elif _fields(text) != en:
                    errors.append(f"agromet rule {rid}: {part} {lang} placeholders differ from en")
        do = r.get("do") or {}
        if not do.get("en"):
            errors.append(f"agromet rule {rid}: nothing to do")
        for lang in ("hi", "mr"):
            if len(do.get(lang, [])) != len(do.get("en", [])):
                errors.append(f"agromet rule {rid}: do list {lang} does not match en")
    return errors


def load_kb(kb_dir: Path = KB_DIR) -> KB:
    kb = KB(
        crops=_strip_notes(_load("crops.json", kb_dir)),
        targets={t["id"]: t for t in _load("targets.json", kb_dir)},
        advisories=_strip_notes(_load("advisories.json", kb_dir)),
        cues=_load("cues.json", kb_dir),
        rules=_load("risk_rules.json", kb_dir)["rules"],
        pesticides=_strip_notes(_load("pesticides.json", kb_dir)),
    )
    tech_file = kb_dir / "icar_technologies.json"
    if tech_file.exists():
        tech = _load("icar_technologies.json", kb_dir)
        kb.institutes, kb.technologies = tech["institutes"], tech["technologies"]
    if (kb_dir / "agromet.json").exists():
        kb.agromet = _load("agromet.json", kb_dir)
    if (kb_dir / "homemade.json").exists():
        kb.homemade = _load("homemade.json", kb_dir)
    if (kb_dir / "registrations.json").exists():
        kb.registrations = _load("registrations.json", kb_dir)["products"]
    if (kb_dir / "reference_photos.json").exists():
        kb.reference_photos = _load("reference_photos.json", kb_dir)["photos"]
    if (kb_dir / "plant_clinics.json").exists():
        kb.clinics = _load("plant_clinics.json", kb_dir)
    errors = validate(kb)
    if errors:
        raise KBError("knowledge base refused:\n  " + "\n  ".join(errors))
    kb._cue_index = {frozenset(c["pair"]): c for c in kb.cues}
    return kb


@lru_cache
def get_kb() -> KB:
    return load_kb()
