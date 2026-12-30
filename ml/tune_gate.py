# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What bar each class has to clear before the app advises on it.

`config.TARGET_GATE` holds a per-class threshold above the global `GATE`, for
classes the model names less reliably than the rest. Two entries were measured
on 2026-09-15, when the model knew twenty classes. It knows forty-six now, and
the end-to-end run on 2026-10-16 showed the newer ones are the weak half: the
gate advised on 74% of held-out photos and was right on 89.4% of those, against
95.3% on the ICAR field photos alone.

This measures the same thing those two entries were measured with, for every
class: take the deployed model's reading of held-out images it has never
trained on (ml/scan.py), and for each class ask what precision it would have
at each candidate bar —

    precision(bar) = right / advised,  advised = top-1 is this class and
                                                 calibrated confidence >= bar

and pick the lowest bar that reaches TARGET_PRECISION, reporting the recall it
costs. A class that cannot reach it at any bar is named: no threshold saves it,
and it wants photos, not arithmetic.

Fitted on one set of photos, reported on another. The bars used to be chosen
on the test photos and the precision they bought was then reported on those
same photos — in-sample, optimistic by construction. Now every bar is chosen
on the validation photos (split.json val + extra_val), and the precision
quoted for it is measured on the test photos (test + extra_test), which no
choice ever looked at.

It also counts the test photos each class was scored on. A class with fewer
than config.MIN_TEST_PHOTOS has no measured precision worth the name (seven of
seven right is a 95% lower bound near 0.59), and is listed in
config.FEW_TEST_PHOTOS: the gate asks or sends it to an expert, never
advises it on its own.

    .venv/bin/python ml/scan.py                 # once per model: the readings
    .venv/bin/python ml/tune_gate.py            # measure and print the table
    .venv/bin/python ml/tune_gate.py --write    # also rewrite HEALTHY_GATE, TARGET_GATE,
                                                # CONFIRM_LOOKALIKE, FEW_TEST_PHOTOS

Nothing is written without --write, and what it writes is the dict, the date
and the numbers behind each entry, in the shape the file already uses.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop("ANNRAKSHAK_VISION", None)  # the real model's screens, not the stub
sys.path.insert(0, str(ROOT / "ml"))

import replay  # noqa: E402  sets up the app's environment
from app.config import MIN_TEST_PHOTOS, TARGET_PRECISION  # noqa: E402
from app.engine import vision  # noqa: E402
from app.engine.gate import is_healthy  # noqa: E402
from app.engine.model import Classifier  # noqa: E402

ART = ROOT / "ml" / "artifacts"
BARS = (0.70, 0.75, 0.80, 0.85, 0.90, 0.95)
# TARGET_PRECISION (app.config): the bar the two measured entries were chosen
# to reach — rice blast went from 0.868 precision at 0.70 to 0.957 at 0.90. A
# class already above it at the global gate needs no entry of its own.

MIN_CONFIRM_ERRORS = 5
"""How many held-out mistakes one look-alike must account for before a class is
asked about it on every photo: fewer is a stray image, not a pattern."""

HEALTHY_STOPS = 0.7
"""The share of sick plants called healthy at the global gate that the healthy
bar must stop. "Healthy" is right often enough at 0.70 for its precision to
pass; what it costs when it is wrong is a disease nobody looks at again."""

MEANINGFUL_GAIN = 0.02
"""How much precision a higher bar must buy a class that cannot reach the
target before it is worth the recall it costs. Below this the bar is noise on a
handful of held-out images, and the class wants photographs instead."""


def readings(s: replay.Scan, model, part: str) -> list[tuple[str, str, float]]:
    """(true target, predicted target, confidence) for every photo of one part
    that the photo checks let through to the gate — the only photos a bar is
    ever compared on."""
    out = []
    for i in range(len(s)):
        if s.part[i] != part or s.variant[i] or not s.truth[i]:
            continue
        fam = None if s.fam[i] != s.fam[i] else float(s.fam[i])
        feat = replay.torch.from_numpy(s.feat[i].astype("float32"))
        if vision.refusal(model, float(s.veg[i]), float(s.sharp[i]), float(s.hue[i]), feat, fam) is None:
            out.append((str(s.truth[i]), str(s.top[i][0]), float(s.conf[i][0])))
    return out


def photos_per_class(s: replay.Scan, part: str) -> dict[str, int]:
    """Photos of each target in one part, whatever the checks made of them."""
    out: dict[str, int] = defaultdict(int)
    for i in range(len(s)):
        if s.part[i] == part and not s.variant[i] and s.truth[i]:
            out[str(s.truth[i])] += 1
    return dict(out)


def called_healthy(said, bar: float) -> tuple[int, int]:
    """(sick plants, healthy plants) told "healthy" if that needs `bar`."""
    told = [t for t, p, c in said if is_healthy(p) and c >= bar]
    return sum(not is_healthy(t) for t in told), sum(is_healthy(t) for t in told)


def healthy_bar(said) -> float:
    """The lowest bar that stops HEALTHY_STOPS of the sick plants called
    healthy at the global gate."""
    missed, _ = called_healthy(said, BARS[0])
    bar = next((b / 100 for b in range(70, 100) if called_healthy(said, b / 100)[0] <= missed * (1 - HEALTHY_STOPS)),
               0.99)
    return max(BARS[0], bar)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="rewrite config.TARGET_GATE, CONFIRM_LOOKALIKE and FEW_TEST_PHOTOS with what is measured")
    args = ap.parse_args()

    s = replay.load()
    meta = json.loads((ART / "meta.json").read_text())
    if s.model_version != meta["model_version"]:
        sys.exit(f"ml/reports/scan.npz is of {s.model_version}, not the deployed model: run ml/scan.py")
    model = Classifier(ART, meta)
    if not model.screens_ready:
        sys.exit("the photo screens are not built for this model: run ml/fit_photo_checks.py first "
                 f"({'; '.join(model.problems)})")
    tune, held = readings(s, model, "tune"), readings(s, model, "report")
    print(f"model: {s.model_version}\nbars fitted on {len(tune)} validation photos, "
          f"reported on {len(held)} test photos the fitting never saw\n")
    rows, needs, confirm = report(tune, args)
    few = {t: n for t, n in sorted(photos_per_class(s, "report").items()) if n < MIN_TEST_PHOTOS}
    print(f"\n{len(few)} class(es) scored on fewer than {MIN_TEST_PHOTOS} test photos — asked about or sent to an "
          "expert, never advised on their own:")
    for t, n in few.items():
        print(f"  {t}: {n}")
    print("\nOn the test photos, at the bars chosen on validation:")
    out_of_sample(held, needs, few)
    healthy = healthy_bar(tune)
    print(f"\n\"healthy\" needs {healthy:.2f}: sick plants told healthy, at {BARS[0]:.2f} -> at the bar")
    for name, said in (("validation", tune), ("test", held)):
        (m0, k0), (m1, k1) = called_healthy(said, BARS[0]), called_healthy(said, healthy)
        print(f"  {name}: {m0} -> {m1}, and healthy plants told so {k0} -> {k1}")
    if args.write:
        write_healthy(healthy, tune, held)
        write_config(needs, rows, held)
        write_confirm(confirm)
        write_few(few)
        print("\nconfig.HEALTHY_GATE, TARGET_GATE, CONFIRM_LOOKALIKE and FEW_TEST_PHOTOS rewritten.")


def advised_right(said, bars: dict[str, float], few: dict[str, int], default: float) -> tuple[int, int]:
    """(advised, right) if every class needed its bar and the thin ones never advised."""
    adv = [(t, p) for t, p, c in said if c >= bars.get(p, default) and p not in few]
    return len(adv), sum(1 for t, p in adv if t == p)


def out_of_sample(held: list, needs: dict[str, float], few: dict[str, int]) -> None:
    base_n, base_k = advised_right(held, {}, {}, BARS[0])
    n, k = advised_right(held, needs, few, BARS[0])
    print(f"  confidence alone at {BARS[0]:.2f}: right on {base_k}/{base_n} ({base_k / max(1, base_n):.3f})")
    print(f"  with the per-class bars and the thin classes held back: right on {k}/{n} ({k / max(1, n):.3f})")
    for t, bar in sorted(needs.items()):
        adv = [(tt, p) for tt, p, c in held if p == t and c >= bar]
        if adv:
            r = sum(1 for tt, p in adv if tt == p)
            short = "  below target: named on the model card" if r / len(adv) < TARGET_PRECISION else ""
            print(f"    {t}: {r}/{len(adv)} at {bar:.2f} ({r / len(adv):.3f}){short}")


def report(said: list, args) -> None:

    # For each class, precision and recall at each candidate bar.
    rows = []
    for target in sorted({t for t, _, _ in said}):
        seen = sum(1 for t, _, _ in said if t == target)
        best = None
        at_bar = {}
        for bar in BARS:
            advised = [(t, p) for t, p, c in said if p == target and c >= bar]
            right = sum(1 for t, p in advised if t == p)
            precision = right / len(advised) if advised else None
            recall = right / seen if seen else 0.0
            at_bar[bar] = (precision, recall, len(advised))
            if best is None and precision is not None and precision >= TARGET_PRECISION:
                best = bar
        base = at_bar[BARS[0]]
        rows.append({"target": target, "seen": seen, "at_gate": base, "bar": best, "at_bar": at_bar})

    print(f"\n{'class':34s} {'held-out':>8s} {'P@0.70':>7s} {'bar':>6s} {'P@bar':>7s} {'recall':>7s}")
    needs: dict[str, float] = {}
    hopeless = []
    for r in rows:
        p0 = r["at_gate"][0]
        if r["bar"] is None:
            hopeless.append(r)
            bar_s, pbar_s, rec_s = "none", "—", "—"
        else:
            p, rec, _ = r["at_bar"][r["bar"]]
            bar_s, pbar_s, rec_s = f"{r['bar']:.2f}", f"{p:.3f}", f"{rec:.3f}"
            if r["bar"] > BARS[0]:
                needs[r["target"]] = r["bar"]
        print(f"{r['target']:34s} {r['seen']:8d} {('—' if p0 is None else f'{p0:.3f}'):>7s} "
              f"{bar_s:>6s} {pbar_s:>7s} {rec_s:>7s}")

    # A class that never reaches the target still gets the bar that does best
    # for it, provided that bar actually buys precision: for the classes with a
    # dozen held-out images the best bar is the global one, and raising it would
    # cost recall for nothing.
    unhelped = []
    for r in hopeless:
        scored = [(b, v) for b, v in r["at_bar"].items() if v[0] is not None]
        if not scored:
            continue
        bar, (p, rec, _) = max(scored, key=lambda kv: kv[1][0])
        base = r["at_gate"][0] or 0.0
        if bar > BARS[0] and p - base >= MEANINGFUL_GAIN:
            needs[r["target"]] = bar
            r["chosen"] = (bar, p, rec, base)
        else:
            unhelped.append(r)

    print(f"\n{len(needs)} class(es) want a bar above the global {BARS[0]:.2f}:")
    for t, bar in sorted(needs.items()):
        p0 = next(r["at_gate"][0] for r in rows if r["target"] == t)
        p1 = r_at = next(r["at_bar"][bar] for r in rows if r["target"] == t)
        print(f"  {t}: {p0:.3f} at {BARS[0]:.2f} -> {p1[0]:.3f} at {bar:.2f} (recall {r_at[1]:.3f})")
    if unhelped:
        print(f"\n{len(unhelped)} class(es) no bar can help — these want photographs, not arithmetic:")
        for r in unhelped:
            best_bar, (best_p, best_rec, _) = max(
                ((b, v) for b, v in r["at_bar"].items() if v[0] is not None),
                key=lambda kv: kv[1][0], default=(None, (None, 0.0, 0)))
            said_best = "—" if best_p is None else f"{best_p:.3f} at {best_bar:.2f} (recall {best_rec:.3f})"
            print(f"  {r['target']}: best {said_best}, on {r['seen']} held-out images")

    # A class no bar makes reliable gets one more check before advice: the
    # field question that tells it from the class it is most often wrongly
    # advised in place of — when one exists and that class is a real share of
    # the mistakes, not one stray photo.
    cues = {frozenset(c["pair"]) for c in json.loads((ROOT / "backend" / "kb" / "cues.json").read_text())}
    confirm: dict[str, tuple[str, int, int, int]] = {}
    for t, bar in sorted({**{r["target"]: BARS[0] for r in rows}, **needs}.items()):
        advised = [(truth, p) for truth, p, c in said if p == t and c >= bar]
        wrong = [truth for truth, p in advised if truth != p]
        if not advised or 1 - len(wrong) / len(advised) >= TARGET_PRECISION:
            continue
        counts = sorted(((wrong.count(w), w) for w in set(wrong)), reverse=True)
        n, partner = counts[0]
        if frozenset((t, partner)) in cues and n >= MIN_CONFIRM_ERRORS and 2 * n >= len(wrong):
            confirm[t] = (partner, n, len(wrong), len(advised))
    print(f"\n{len(confirm)} class(es) get a look-alike question before advice:")
    for t, (partner, n, w, a) in confirm.items():
        print(f"  {t}: {w} of {a} advised were wrong, {n} of them {partner}")

    return rows, needs, confirm


def write_healthy(bar: float, tune: list, held: list) -> None:
    from datetime import date

    cfg = ROOT / "backend" / "app" / "config.py"
    s = cfg.read_text()
    start = s.index("HEALTHY_GATE = ")
    end = s.index("def gate_for(")
    (v0, _), (v1, _) = called_healthy(tune, BARS[0]), called_healthy(tune, bar)
    (t0, h0), (t1, h1) = called_healthy(held, BARS[0]), called_healthy(held, bar)
    cfg.write_text(s[:start] + f'''HEALTHY_GATE = {bar:.2f}
"""How sure one photo must be before the farmer is told the plant is healthy.

The other bars are about right answers per answer given (TARGET_PRECISION), and
at GATE "healthy" passes that easily. But its mistakes are the costliest the
app can make: a sick plant called healthy gets no advice, no follow-up and no
expert while the disease spreads. So it has a bar of its own, chosen by
ml/tune_gate.py on the validation photos ({date.today()}) as the lowest that stops
{HEALTHY_STOPS:.0%} of those misses: {v0} sick plants called healthy at GATE, {v1} at this
bar. On the test photos, which no choice looked at, {t0} became {t1}, and {h0 - h1} of
{h0} healthy plants go to an expert instead of being told so."""


''' + s[end:])


def write_config(needs: dict[str, float], rows: list[dict], held: list) -> None:
    """Rewrite the dict in backend/app/config.py, keeping the shape and the
    docstring's habit of carrying the numbers behind each entry."""
    from datetime import date

    cfg = ROOT / "backend" / "app" / "config.py"
    s = cfg.read_text()
    start = s.index("TARGET_GATE = {")
    end = s.index("assert all(v >= GATE for v in TARGET_GATE.values())")

    lines = ["TARGET_GATE = {"]
    for t, bar in sorted(needs.items()):
        lines.append(f'    "{t}": {bar:.2f},')
    lines.append("}")
    detail = []
    for t, bar in sorted(needs.items()):
        r = next(x for x in rows if x["target"] == t)
        p0 = r["at_gate"][0]
        p1, rec, _ = r["at_bar"][bar]
        mark = "" if p1 >= TARGET_PRECISION else " (best)"
        adv = [(tt, p) for tt, p, c in held if p == t and c >= bar]
        test = (f"; test {sum(1 for tt, p in adv if tt == p)}/{len(adv)}" if adv else "; no test photo advised")
        detail.append(f"{t.replace('_', ' ')} {p0:.3f} -> {p1:.3f} at {bar:.2f} (recall {rec:.3f}){mark}{test}")
    body = ";\n".join(detail) if detail else "nothing above the global gate"
    lines += [
        '"""Classes the model names less reliably than the rest must clear a higher',
        "bar before the app advises them — in the photo gate and for a 'strong' view",
        f"in the live walk. Chosen by ml/tune_gate.py on the validation photos ({date.today()}),",
        f"the lowest bar reaching {TARGET_PRECISION:.2f} precision, or, where no bar",
        "reaches it, the bar that does best — those are marked (best) and want more",
        "field photographs rather than more arithmetic. Validation precision at the",
        "global gate -> at the bar, then the same bar on the test photos, which no",
        "choice looked at:",
        f"{body}.",
        "Between GATE and this bar the gate asks the look-alike question or sends the",
        "photo to an expert. Drop an entry once expert confirmations show the class",
        'holds up on farmers\' field photos."""',
        "",
    ]
    cfg.write_text(s[:start] + "\n".join(lines) + s[end:])


def write_confirm(confirm: dict[str, tuple[str, int, int, int]]) -> None:
    from datetime import date

    cfg = ROOT / "backend" / "app" / "config.py"
    s = cfg.read_text()
    start = s.index("CONFIRM_LOOKALIKE: dict[str, str] = {")
    end = s.index("def lookalike_for(")
    lines = ["CONFIRM_LOOKALIKE: dict[str, str] = {"]
    lines += [f'    "{t}": "{p}",' for t, (p, *_rest) in confirm.items()]
    lines.append("}")
    detail = [f"{t.replace('_', ' ')}: {w} of {a} advised were wrong, {n} of them {p.replace('_', ' ')}"
              for t, (p, n, w, a) in confirm.items()]
    lines += [
        '"""Classes that stay below the target precision at every bar, and whose',
        "mistakes are mostly one look-alike that a field question separates. When the",
        "model names one of these above its bar, the farmer is asked that question",
        "before the advice (LOOKALIKE_CONFIRM); the answer settles it the way it does",
        f"for two close guesses. Measured by ml/tune_gate.py on the validation photos ({date.today()}):",
        (";\n".join(detail) if detail else "none") + '."""',
        "",
        "",
        "",
    ]
    cfg.write_text(s[:start] + "\n".join(lines) + s[end:])


def write_few(few: dict[str, int]) -> None:
    from datetime import date

    cfg = ROOT / "backend" / "app" / "config.py"
    s = cfg.read_text()
    start = s.index("FEW_TEST_PHOTOS: dict[str, int] = {")
    end = s.index("CONFIRM_LOOKALIKE: dict[str, str] = {")
    lines = ["FEW_TEST_PHOTOS: dict[str, int] = {"]
    lines += [f'    "{t}": {n},' for t, n in few.items()]
    lines.append("}")
    lines += [
        '"""Classes the deployed model was scored on fewer than MIN_TEST_PHOTOS test',
        f"photos of, with the count. Counted by ml/tune_gate.py on the test split ({date.today()}).",
        "Drop an entry once more photos (or expert confirmations) take it past the",
        'minimum."""',
        "",
        "",
        "",
    ]
    cfg.write_text(s[:start] + "\n".join(lines) + s[end:])


if __name__ == "__main__":
    main()
