# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Build a demo history by running the REAL flows — nothing is inserted directly.

    .venv/bin/python backend/demo_story.py               # reset DB, seed, play the story
    .venv/bin/python backend/demo_story.py --presenter   # the same, and seed the presenter accounts
    .venv/bin/python backend/demo_story.py --keep        # play on top of the current DB

Any other switch goes on to backend/seed.py (--season-day, --presenter-email),
which refuses one it does not know. The reset runs only against a database on
this machine (seed.refuse_shared_database), so point ANNRAKSHAK_DB_URL at a
demonstration database of its own:

    export ANNRAKSHAK_DB_URL=sqlite:///$PWD/backend/.data/demo.db
    .venv/bin/python backend/demo_story.py --presenter

What it does:
  1. seeds the demo farms (backend/seed.py) and runs a risk sweep over them;
  2. for each shared demo field, sends held-out TEST photos of that crop (never
     seen in training, from ml/artifacts/split.json) through the diagnosis;
  3. answers any Doubt Doctor question the way a farmer who knows the truth
     would (the dataset's label says which lesion it is);
  4. resolves escalated cases with the dataset's ground-truth label, under a
     reviewer name that says exactly that — except a few left open for the
     expert console;
  5. sends a sample or two to a plant clinic — one answered, one still out —
     so the waiting state and the result loop are both on the screens;
  6. marks some of the alerts as inspected, and says on every one of them that
     the inspection is simulated.

The shared demo fields are read-only to every request, by design: every
visitor is handed the same four, so no visitor may change them. The story is
the one writer they have, and it writes through the same functions a farmer's
photo, a Doubt Doctor answer and an officer's verdict go through
(app.services), not through a request that the read-only rule would rightly
refuse. Nothing is inserted by hand, so the officials' dashboard shows the
model's real behaviour on unseen photos: how often it advised, asked or
escalated, and how often the ground truth confirmed or corrected it.

Only the shared fields get a history. The presenter accounts are ordinary
accounts, and what is on them is what was done on them; the neighbours are
there to be warned by a confirmed case, which is what step 4 does.

Needs a trained model in ml/artifacts/.
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from sqlalchemy import select  # noqa: E402

import seed  # noqa: E402
from app import office, services  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.engine import vision  # noqa: E402
from app.kb import get_kb  # noqa: E402
from app.models import Alert, Case, Farm, Problem  # noqa: E402

ROOT = HERE.parent
REVIEWER = "Demo reviewer (dataset ground-truth label)"
PHOTOS_PER_FARM = 2
LEAVE_OPEN = 3  # escalated cases left unresolved, so the expert console has a queue
LAB_NOTE = ("Demonstration result: the ICAR dataset's label for this held-out photo. "
            "No sample was sent to this centre.")
"""The centre is a real one from the directory, so the story must not say it
examined anything: what stands in for its answer is the dataset's label."""
REFER_TO_LAB = 2  # samples sent to a plant clinic: one gets its result back, one is still out

# A high alert gets somebody out to look far more often than a low one does,
# and what they find follows the same slope. Without this the follow-up column
# reads zero everywhere and the console looks like nobody ever acted. These are
# draws, not visits, so every one is recorded as simulated (SIMULATED) and the
# officer console labels the demo line's figures as demonstration data.
WALKED = {"high": 0.75, "medium": 0.45, "low": 0.15}
FOUND = {"high": 0.70, "medium": 0.45, "low": 0.20}
SIMULATED = "Simulated by backend/demo_story.py: a random draw, not a field visit."


def class_to_target() -> dict[str, str]:
    meta = json.loads((vision.ARTIFACTS / "meta.json").read_text())
    return meta["class_to_target"]


def test_photos() -> dict[str, list[str]]:
    """Held-out photos by crop, in a fixed shuffled order."""
    test = json.loads((vision.ARTIFACTS / "split.json").read_text())["test"]
    by_crop: dict[str, list[str]] = {}
    for path in test:
        cls = path.split("/")[-2]
        by_crop.setdefault(cls.split("_")[0], []).append(path)
    rng = random.Random(26131)
    for paths in by_crop.values():
        rng.shuffle(paths)
    return by_crop


def shared_fields(db) -> list[Farm]:
    """The four fields every demo visitor is shown (app.auth.is_shared_demo)."""
    return list(db.scalars(select(Farm).where(Farm.is_demo.is_(True), Farm.user_id.is_(None))
                           .order_by(Farm.id)).all())


def sweep(db, kb) -> dict:
    """The risk sweep an officer runs, over the demo line only."""
    farms = db.scalars(select(Farm).where(Farm.is_demo.is_(True))).all()
    results = [services.run_risk(db, kb, f) for f in farms]
    return {"farms": len(results), "alerts_issued": sum(len(r["issued"]) for r in results)}


def play_photo(db, kb, farm: Farm, path: str, truth: str, rng: random.Random, stats: Counter) -> None:
    """One held-out photo through the diagnosis, the question if it asks one,
    and the verdict if it reaches an expert."""
    r = services.diagnose(db, kb, farm, (ROOT / path).read_bytes(), farm.lang)
    outcome = r["gate"]["outcome"]
    top = r["gate"]["alternatives"][0]["id"] if r["gate"]["alternatives"] else None
    stats[outcome] += 1
    case_id = (r.get("case") or {}).get("id")

    if outcome == "clarify":
        cue = next(x for x in kb.cues if x["id"] == r["clarify"]["cue_id"])
        answer = "yes" if truth == cue["yes_means"] else "no" if truth in cue["pair"] else "unknown"
        out = services.answer_clarify(db, kb, db.get(Problem, r["problem_id"]), cue["id"], answer, farm.lang)
        stats[f"clarify→{out['outcome']}"] += 1
        case_id = (out.get("case") or {}).get("id")

    if case_id and truth in kb.targets and stats["left_open"] < LEAVE_OPEN and rng.random() < 0.35:
        stats["left_open"] += 1  # keep a live queue for the expert console
    elif case_id and truth in kb.targets:
        # A couple of cases go to a plant clinic instead of closing, so the
        # queue, the farmer's screen and the district's arithmetic all show
        # the waiting state a referral really has.
        refer = stats["referred_to_lab"] < REFER_TO_LAB
        res = services.resolve_case(
            db, kb, db.get(Case, case_id), verdict="confirmed" if truth == top else "corrected",
            final_label=truth, expert_name=REVIEWER, referred_to_lab=refer,
            notes="Resolved with the dataset's own label for this held-out photo.")
        stats[f"expert_{res['verdict']}"] += 1
        stats["spread_alerts"] += res["spread_alerts"]
        if refer:
            stats["referred_to_lab"] += 1
            print(f"    sample referred to {res['lab_referral']['lab']['name']}")
            if stats["referred_to_lab"] == 1:   # the first one answers; the rest wait
                services.record_lab_result(db, kb, services.pending_referral(db, r["problem_id"]),
                                           result_label=truth, notes=LAB_NOTE, officer_name=REVIEWER)
                stats["lab_results"] += 1
    elif outcome == "advise" and truth in kb.targets:
        stats["advised_correct" if top == truth else "advised_wrong"] += 1
    print(f"  {farm.farmer_name:22s} {farm.crop:7s} truth={truth:32s} top={top or '-':32s} → {outcome}")


def record_inspections(db, rng: random.Random, stats: Counter) -> None:
    """Most farmers ring the office rather than open the app, and a scout walks
    the worst blocks either way. The demo line has had no scouts, so these are
    draws, and each says so in the office's record of who did what -- on the
    demo line's side of it, so no real supervisor's log ever shows one."""
    alerts = db.scalars(select(Alert).join(Farm, Farm.id == Alert.farm_id)
                        .where(Farm.is_demo.is_(True), Alert.outcome.is_(None)).order_by(Alert.id)).all()
    for a in alerts:
        if rng.random() > WALKED.get(a.level, 0.3):
            continue
        a.outcome = "found" if rng.random() < FOUND.get(a.level, 0.4) else "nothing_found"
        a.outcome_at = datetime.now()
        office.record(db, actor=None, demo=True, action="record_inspection", subject="alert",
                      subject_id=a.id, detail={"outcome": a.outcome, "note": SIMULATED,
                                               "farm_id": a.farm_id, "simulated": True})
        stats[f"inspected_{a.outcome} (simulated)"] += 1
    db.commit()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    keep, to_seed = "--keep" in argv, [a for a in argv if a != "--keep"]
    if keep and to_seed:
        # With --keep nothing is reseeded, so a switch meant for the seed
        # would be dropped without a word and the run would look as asked.
        sys.exit(f"--keep plays on the database as it is; {' '.join(to_seed)} is for a reseed, "
                 "so leave out one or the other")
    if vision.model_status()["is_stub"]:
        sys.exit("No trained model in ml/artifacts — run ml/train.py first (the story would only replay the stub).")
    if not keep and (code := seed.main(["--reset", *to_seed])):
        # seed.py has just printed which fields are NOT READY. A story played
        # on a field out of season raises alerts no real field would get, and
        # a zero exit under those lines is easy to miss before going on stage.
        print("\nstory not played: fix the fields above first (seed.py --season-day)")
        return code
    kb = get_kb()
    c2t = class_to_target()
    by_crop = test_photos()
    rng = random.Random(26131)
    stats = Counter()
    with SessionLocal() as db:
        print(f"risk sweep: {sweep(db, kb)}")
        for farm in shared_fields(db):
            if not kb.crops[farm.crop]["photo_diagnosis"]:
                continue
            pool = by_crop.get(farm.crop, [])
            for _ in range(PHOTOS_PER_FARM):
                if not pool:
                    break
                path = pool.pop()
                play_photo(db, kb, farm, path, c2t[path.split("/")[-2]], rng, stats)
        record_inspections(db, rng, stats)
    print("\nstory:", dict(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
