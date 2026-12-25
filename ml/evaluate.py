# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What the deployed model and its gate actually do, measured where no choice was made.

Every figure the README and the officer's model card quote used to come from
somewhere different: the 126 ICAR photos for the headline, a live run against
an older model for "right when it answers", gate bars chosen on the very test
photos they were then reported on, and a dataset line written by hand two
retrains ago. A judge comparing /health, the model card and the README saw
three different models.

This is the one place those figures come from. It replays the server's own
decision on every test photo — the photo checks (vision.refusal), then the
gate with the knowledge base, as services.diagnose calls it — over the readings
ml/scan.py took of the deployed model, and writes the result into
ml/artifacts/meta.json under "measured":

  - per crop and overall: test photos, top-1, how often the app answers
    directly, and how often that answer is right, each with a 95% interval;
  - the ICAR field photos on their own (126, rice and maize only);
  - every class, and which ones are still "learning" (config.FEW_TEST_PHOTOS);
  - photos of plants that are none of our crops (data/raw/ood_plants, the half
    the other-plant check was not built from), and blurred and JPEG-damaged
    copies of test photos.

The test photos are split.json test + extra_test; every bar and photo check
was fitted on val + extra_val (ml/tune_gate.py, ml/fit_photo_checks.py), so
none of these numbers is in-sample.

It also writes, under "extra_test", what the gate alone makes of the deployed
model per crop on its own test split (replay.simulate, the tally a training run
keeps), as a record; and the "dataset" line, from the split itself. The next
candidate is not compared with that record: ml/train.py scores the deployed
weights again on the candidate's own test photos (train.score_deployed).

    .venv/bin/python ml/evaluate.py            # print
    .venv/bin/python ml/evaluate.py --write    # also meta.json, ml/measured.json and the README block
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))

import replay  # noqa: E402  sets up the app's environment
from damage import VARIANTS  # noqa: E402
from deploy_checks import OTHER_PLANT_ADVISE_MAX  # noqa: E402
from holdout import target_of  # noqa: E402
from splits import NEAR_DUPLICATE_BITS, dataset_description, near_duplicate_share, near_twins, with_dhash  # noqa: E402

from app.config import FEW_TEST_PHOTOS, MIN_TEST_PHOTOS, TARGET_PRECISION  # noqa: E402
from app.engine.gate import crop_of, is_healthy, short_of_target  # noqa: E402

ART = ROOT / "ml" / "artifacts"
README = ROOT / "README.md"
RECORD = ROOT / "ml" / "measured.json"
PUBLISHED = ("model_version", "trained_at", "dataset", "split", "classes", "model_targets", "class_to_target",
             "test", "gate_on_test", "deploy_checks", "benchmark", "benchmark_note", "measured", "measured_live")
"""What of meta.json is published. meta.json sits beside the weights and is not
in the repository, so the README's figures could be checked by nobody but the
person who made them."""
START = "<!-- model-measured:start (written by ml/evaluate.py --write; edit that, not this) -->"
END = "<!-- model-measured:end -->"
CROPS = ("rice", "maize", "cotton", "soybean")


def tally(s: replay.Scan, decided: list[tuple[int, replay.Decision]]) -> dict:
    """replay.summary, plus top-1 and the two rates a reader needs, each with
    the count behind it and its 95% interval."""
    out = replay.summary(s, decided)
    n = out["n"]
    top1 = sum(1 for i, _ in decided if s.truth[i] and s.top[i][0] == s.truth[i])
    out |= {"top1": top1, "top1_ci": replay.wilson(top1, n),
            "advise_pct": round(100 * out["advise"] / n, 1) if n else None,
            "precision": round(out["right"] / out["advise"], 4) if out["advise"] else None,
            "precision_ci": replay.wilson(out["right"], out["advise"])}
    return out


def measure(s: replay.Scan, model, kb, icar_paths: set[str], twins: set[str] = frozenset()) -> dict:
    """The app's decision on every test, non-crop and damaged photo, tallied.
    `twins`: the test photos with a near copy in training, left out of
    "no_near_copy", the fairer score of a model whose split was cut photo by
    photo."""
    genuine = (s.part == "report") & (s.variant == "") & (s.truth != "")
    rows = replay.decide_all(model, kb, s, genuine)
    crop = np.array([crop_of(str(t)) if t else "" for t in s.truth])

    per_class = {}
    for t in sorted({str(x) for x in s.truth[genuine]}):
        mine = [(i, d) for i, d in rows if s.truth[i] == t]
        said = [(i, d) for i, d in rows if d.outcome == "advise" and d.top == t]
        per_class[t] = {"n": len(mine), "top1": sum(1 for i, _ in mine if s.top[i][0] == t),
                        "advised": len(said), "right": sum(1 for i, _ in said if s.truth[i] == t),
                        "learning": t in FEW_TEST_PHOTOS or len(mine) < MIN_TEST_PHOTOS}

    damaged = {}
    for v in VARIANTS:
        m = (s.part == "report") & (s.variant == v) & (s.truth != "")
        damaged[v] = tally(s, replay.decide_all(model, kb, s, m))

    return {
        "overall": tally(s, rows),
        "no_near_copy": tally(s, [(i, d) for i, d in rows if s.path[i] not in twins]),
        "icar_field": tally(s, [(i, d) for i, d in rows if s.path[i] in icar_paths]),
        # Farmers' own phones in their own fields (split.json field_test), the
        # one test the public datasets cannot be: empty until experts confirm
        # cases and a training run keeps a share of them out.
        "farmer_field": tally(s, [(i, d) for i, d in rows if s.source[i] == "confirmed"]),
        "by_crop": {c: tally(s, [(i, d) for i, d in rows if crop[i] == c]) for c in CROPS
                    if any(crop[i] == c for i, _ in rows)},
        "per_class": per_class,
        "learning": {t: v["n"] for t, v in per_class.items() if v["learning"]},
        "below_target": short_of_target(per_class),
        "other_plants": tally(s, replay.decide_all(model, kb, s, replay.is_ood_report(s))),
        "damaged": damaged,
    }


def simulated_by_crop(s: replay.Scan, meta: dict, paths: set[str], variants: tuple[str, ...]) -> dict:
    """replay.simulate per crop over the extra_test readings (or their damaged
    copies): the deployed model's side of the next candidate's crop checks,
    counted exactly as ml/train.py counts the candidate's."""
    by_crop: dict[str, list] = {}
    for i in range(len(s)):
        if s.part[i] != "report" or s.variant[i] not in variants or not s.truth[i] or s.path[i] not in paths:
            continue
        truth = str(s.truth[i])
        ranked = [(str(t), float(c)) for t, c in zip(s.top[i], s.conf[i]) if t]
        by_crop.setdefault(crop_of(truth), []).append((ranked, crop_of(truth), truth))
    return {c: replay.simulate(rows, meta.get("model_targets")) for c, rows in sorted(by_crop.items())}


def dataset_line(split: dict, class_to_target: dict[str, str]) -> str:
    """meta["dataset"], from every photo in the split: what the model was
    trained and tested on, by crop and source."""
    rows = []
    for paths in split.values():
        for p in paths:
            t = target_of(Path(p).parent.name, class_to_target)
            if t:
                rows.append({"path": p, "crop": crop_of(t)})
    return dataset_description(rows)


def with_hashes(split: dict, processed: Path = ROOT / "data" / "processed") -> dict[str, list[dict]]:
    """The extra training and test photos, each with its dHash."""
    known = {}
    for manifest in processed.glob("*_images.csv"):
        with manifest.open() as f:
            known.update({r["path"]: r.get("dhash") or "" for r in csv.DictReader(f)})
    return {k: with_dhash([{"path": p, "dhash": known.get(p, "")} for p in split.get(k, [])])
            for k in ("extra_train", "extra_test")}


def near_duplicates(rows: dict[str, list[dict]]) -> dict[str, dict]:
    """How many of the deployed split's extra test photos have a training
    photo within NEAR_DUPLICATE_BITS, per source. The deployed model was split
    photo by photo, before ml/splits.py grouped near-duplicates; this is how
    much that flatters its extra-source figures, said rather than hidden."""
    out = near_duplicate_share(rows["extra_test"], rows["extra_train"])
    return {src: v | {"share": round(v["near"] / v["n"], 4) if v["n"] else None} for src, v in out.items()}


# --- end to end, through the real API (ml/live_eval.py) -------------------------

def walk_result(truth: str, seen: list[str], possible: list[str]) -> str:
    """One live walk, judged: right when the true problem is reported as seen
    (two separate close-ups agreeing) — "right (+ another)" when a second
    problem was reported as seen with it — or, for a healthy class, when
    nothing is; cautious when it is only shown as possible and sent to an
    expert; wrong when a different problem is reported as seen."""
    if truth.endswith("_healthy"):
        return "right" if not seen else "wrong"
    if truth in seen:
        return "right" if len(seen) == 1 else "right (+ another)"
    if truth in possible and not seen:
        return "cautious"
    return "wrong" if seen else "missed"


def end_to_end(photo: list[dict], walks: list[dict], model_version: str) -> dict:
    """ml/live_eval.py's run, counted for meta.json["measured_live"]: every
    test photo posted to the real diagnose endpoint, and one full live walk
    per class over the real socket. Recorded with the model it ran on, so the
    README quotes it only while that model serves — it used to quote a run of
    a model two retrains old."""
    adv = [r for r in photo if r["outcome"] == "advise"]
    right = sum(1 for r in adv if r["top"] == r["truth"])
    outcomes = Counter(r["outcome"] for r in photo)
    judged = Counter(walk_result(r["truth"], r["seen"], r["possible"]) for r in walks)
    return {
        "date": str(date.today()), "model_version": model_version,
        "photos": {"n": len(photo), "advise": len(adv), "right": right,
                   "precision": round(right / len(adv), 4) if adv else None,
                   "precision_ci": replay.wilson(right, len(adv)),
                   **{k: outcomes[k] for k in ("clarify", "escalate", "retake")}},
        "walks": {"n": len(walks), "right": judged["right"] + judged["right (+ another)"],
                  "right_with_another": judged["right (+ another)"],
                  **{k: judged[k] for k in ("cautious", "missed", "wrong")}},
    }


def live_lines(meta: dict) -> list[str]:
    """The README's end-to-end paragraph, or nothing when the recorded run is
    of another model than the one serving."""
    live = meta.get("measured_live") or {}
    if live.get("model_version") != meta["model_version"]:
        return []
    p, w = live["photos"], live["walks"]
    also = (f" ({w['right_with_another']} of them also reported a second problem as seen)"
            if w["right_with_another"] else "")
    return ["", f"**End to end, as a farmer uses it** (`ml/live_eval.py`, {live['date']}, this model): "
                f"{p['n']:,} test photos posted to the real diagnose endpoint were answered directly "
                f"{_share(p['advise'], p['n'])} of the time and right **{_pct(p['precision'])}**"
                f"{_ci(p['precision_ci'])} of those, with {p['clarify']} asked a field question, "
                f"{p['escalate']} sent to an expert and {p['retake']} asked for a retake. One full live "
                f"video-call walk per class, {w['n']} walks: **{w['right']} right**{also}, "
                f"{w['cautious']} cautious, {w['missed']} missed, {w['wrong']} wrong."]


# --- the README block -----------------------------------------------------------

def _pct(x: float | None, digits: int = 1) -> str:
    return "—" if x is None else f"{100 * x:.{digits}f}%"


def _share(k: int, n: int, digits: int = 0) -> str:
    return _pct(k / n if n else None, digits)


def _ci(ci) -> str:
    return "" if not ci else f" ({100 * ci[0]:.1f}–{100 * ci[1]:.1f})"


def _row(label: str, v: dict) -> str:
    return (f"| {label} | {v['n']:,} | {_share(v['top1'], v['n'], 1)} | {v['advise_pct']}% | "
            f"**{_pct(v['precision'])}**{_ci(v['precision_ci'])} of {v['advise']:,} |")


def readme_block(meta: dict) -> str:
    """The README's model section, from meta.json alone, so it cannot drift
    from the model card: both read the same record."""
    m = meta["measured"]
    t = meta.get("test") or {}
    trained = (meta.get("trained_at") or "")[:10]
    # The healthy plant of each crop is a class and not a problem: "45 advisory
    # targets" used to count all four of them.
    named = set(meta.get("model_targets") or meta.get("class_to_target", {}).values())
    healthy = sum(is_healthy(t) for t in named)
    lines = [
        f"Deployed: `{meta['model_version']}` (trained {trained}), **{len(meta['classes'])} classes: "
        f"{len(named) - healthy} diseases, pests and disorders, and the healthy plant of {healthy} crops**. "
        f"Measured {m['date']} by `ml/evaluate.py`: the "
        "app's own decision — photo checks, then the gate — replayed on test photos that no training step, "
        "confidence bar or photo check ever used (bars and checks are fitted on the validation photos). "
        "95% intervals in brackets.",
        "",
        "| Test photos | n | Top-1 | Answered directly | Right when answered |",
        "|---|---|---|---|---|",
    ]
    lines += [_row(c, m["by_crop"][c]) for c in CROPS if c in m["by_crop"]]
    lines.append(_row("**all four crops**", m["overall"]))
    if m.get("no_near_copy"):
        lines.append(_row("without the photos that have a near copy in training", m["no_near_copy"]))
    lines.append(_row("ICAR field photos alone (rice, maize)", m["icar_field"]))
    farmers = m.get("farmer_field") or {}
    if farmers.get("n"):
        lines.append(_row("farmers' own photos, expert-confirmed", farmers))
    else:
        lines += ["", "None of these test photos is yet a farmer's own phone in their own field: every row is a "
                      "public dataset. As experts confirm cases, `ml/export_confirmed.py` exports them and the next "
                      "training run keeps one farm in three out of training as that test (`ml/splits.py`), and it "
                      "is added here as its own row."]
    o = m["other_plants"]
    before = m.get("other_plants_before")
    lines += [
        "",
        "Photos that are **none of our crops** (beans, weeds, PlantVillage's other crops; the half the "
        f"other-plant check was not built from): advice on **{o['advise']} of {o['n']}** "
        f"({_share(o['advise'], o['n'], 1)})"
        + (f", down from {before['advise']} of {before['n']} before the check" if before else "")
        + f"; {o['retake']} were sent back for a photo of the farmer's own crop.",
    ]
    absent = m.get("other_plants_absent_from_bank") or {}
    if absent:
        lines.append("A kind of plant the check has never seen does worse — advice on "
                     + ", ".join(f"{k} {v['advise']} of {v['n']}" for k, v in sorted(absent.items()))
                     + " with that set left out of its bank — so the bank should grow with every "
                       "expert-confirmed \"something else\".")
    d = m["damaged"]
    lines += [
        "",
        "Blurred photos are sent back for a retake instead of read: of test photos blurred by 4 px, "
        f"{_share(d['blur4']['retake'], d['blur4']['n'])} are; by 6 px, {_share(d['blur6']['retake'], d['blur6']['n'])}. "
        f"Lightly blurred (2 px) photos that get through are answered right {_pct(d['blur2']['precision'])} "
        "of the time.",
    ]
    lines += live_lines(meta)
    if m["learning"]:
        lines += ["", f"**Still learning** — fewer than {MIN_TEST_PHOTOS} test photos, so never advised on their "
                      "own (the farmer is asked one field question, or an expert looks): "
                  + ", ".join(f"{k.replace('_', ' ')} ({n})" for k, n in m["learning"].items()) + "."]
    short = m.get("below_target") or short_of_target(m.get("per_class") or {})
    if short:
        lines += ["", f"**Answered on their own, but right less than {TARGET_PRECISION:.0%} of the time on the test "
                      "photos** (each bar was chosen on validation photos; the pooled figure above hides these): "
                  + ", ".join(f"{k.replace('_', ' ')} ({v['right']} of {v['advised']})" for k, v in short.items())
                  + "."]
    near = m.get("near_duplicates") or {}
    if near:
        worst = sorted(((v["share"] or 0, k) for k, v in near.items() if v["n"] >= 50), reverse=True)[:4]
        n = sum(v["n"] for v in near.values())
        k = sum(v["near"] for v in near.values())
        lines += ["", f"**Read the extra-source rows with care.** This model's test split was cut photo by photo, "
                      f"before near-duplicates were grouped: {k:,} of its {n:,} extra test photos "
                      f"({_share(k, n)}) have a training photo within {NEAR_DUPLICATE_BITS} bits of dHash — "
                  + ", ".join(f"{src} {100 * sh:.0f}%" for sh, src in worst)
                  + ". The next training run splits by near-duplicate group (`ml/splits.py`) and keeps every "
                    "group holding a photo this model trained on in training, so its test photos are unseen by "
                    "both models and both are scored on them; `ml/train.py --hold-out-source`, from ImageNet "
                    "weights only, measures a whole source it never trained on."]
    if t:
        lines += ["", f"On the 126 ICAR photos: macro-F1 {t['f1']:.2f}, calibration error "
                      f"{t['ece_before']:.3f} → {t['ece_after']:.3f} after temperature scaling."]
    checks = meta.get("deploy_checks") or []
    if checks:
        failed = [c for c in checks if not c["passed"]]
        lines += ["", f"This model went live after {len(checks)} recorded deploy check(s)"
                      + (f", {len(failed)} failed" if failed else ", all passed") + ". Every retrain from here is "
                      "compared with it on every class, every crop and blurred photos (`ml/deploy_checks.py`), "
                      "and is refused if any is worse beyond what the photo counts explain, or if it advises on "
                      f"more than {OTHER_PLANT_ADVISE_MAX:.0%} of the other-plant photos."]
    bench = meta.get("benchmark") or []
    if bench:
        lines += ["", "An earlier comparison of approaches, on ICAR photos only, from the two-crop model this one "
                      "was grown from — kept for the method, not as this model's score:", "",
                  "| Method | Test accuracy | Macro-F1 |", "|---|---|---|"]
        lines += [f"| {b['model'].replace('_', ' ')} | {_pct(b['accuracy'])} | {b['f1']:.3f} |" for b in bench]
    return "\n".join(lines)


def write_readme(block: str, readme: Path = README) -> None:
    s = readme.read_text()
    if START not in s or END not in s:
        raise SystemExit(f"{readme.name} has no model block to write into ({START} ... {END})")
    head, rest = s.split(START, 1)
    _, tail = rest.split(END, 1)
    readme.write_text(f"{head}{START}\n{block}\n{END}{tail}")


def publish(meta: dict, readme: Path = README, record: Path = RECORD) -> None:
    """Write the public record (ml/measured.json) and the README's model
    section from it, together: the section is rebuilt from the record in the
    tests (tests/test_docs.py), so neither can change without the other."""
    kept = {k: meta[k] for k in PUBLISHED if k in meta}
    write_readme(readme_block(kept), readme)
    record.write_text(json.dumps(kept, indent=1, ensure_ascii=False) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="write meta.json and the README block")
    args = ap.parse_args()
    os.environ.pop("ANNRAKSHAK_VISION", None)  # the real model's screens, not the stub

    from app.engine.model import Classifier  # noqa: PLC0415  needs the weights
    from app.kb import get_kb  # noqa: PLC0415

    s = replay.load()
    meta = json.loads((ART / "meta.json").read_text())
    if s.model_version != meta["model_version"]:
        sys.exit(f"ml/reports/scan.npz is of {s.model_version}, not the deployed model: run ml/scan.py")
    model = Classifier(ART, meta)
    if not model.screens_ready:
        sys.exit("the photo screens are not built for this model: run ml/fit_photo_checks.py first")
    split = json.loads((ART / "split.json").read_text())
    other = json.loads((ART / "other_plants.json").read_text()).get("measured", {})

    hashed = with_hashes(split)

    m = {"date": str(date.today()), "model_version": meta["model_version"],
         "fitted_on": "validation photos (split.json val + extra_val)",
         "reported_on": "test photos (split.json test + extra_test), never used to fit anything",
         **measure(s, model, get_kb(), set(split.get("test", [])),
                   near_twins(hashed["extra_test"], hashed["extra_train"])),
         "other_plants_before": other.get("other_plants_before"),
         "other_plants_absent_from_bank": other.get("absent_from_bank")}
    for label, v in [*m["by_crop"].items(), ("all", m["overall"]), ("no copy", m["no_near_copy"]), ("ICAR field", m["icar_field"])]:
        print(f"{label:12s} n={v['n']:5d}  top-1 {v['top1'] / max(1, v['n']):.3f}  answered {v['advise_pct']}%  "
              f"right {v['precision']} {v['precision_ci']} of {v['advise']}")
    o = m["other_plants"]
    print(f"other plants: advised {o['advise']} of {o['n']}; damaged: "
          + ", ".join(f"{k} retake {v['retake']}/{v['n']}" for k, v in m["damaged"].items()))
    print(f"learning: {m['learning']}")

    if args.write:
        extra = set(split.get("extra_test", []))
        m["near_duplicates"] = near_duplicates(hashed)
        print("near-duplicates of a training photo in extra_test:",
              {k: v["share"] for k, v in m["near_duplicates"].items()})
        meta["measured"] = m
        meta["dataset"] = dataset_line(split, meta["class_to_target"])
        meta.setdefault("extra_test", {})
        meta["extra_test"]["gate_by_crop"] = simulated_by_crop(s, meta, extra, ("",))
        meta["extra_test"]["gate_damaged_by_crop"] = simulated_by_crop(s, meta, extra, VARIANTS)
        meta["benchmark_note"] = ("ICAR-only comparison of approaches from an earlier two-crop run; "
                                  "not a score of this model")
        meta.pop("sha256", None)  # the file changed: ml/model_release.py pack records it again
        (ART / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
        publish(meta)
        print("\nwrote ml/artifacts/meta.json (measured, dataset, extra_test.gate_by_crop), ml/measured.json and "
              "the README block; "
              "next: ml/model_release.py pack")


if __name__ == "__main__":
    main()
