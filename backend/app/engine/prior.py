# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""'Learns from field confirmations' — a count-based local prior.

Each expert confirmation or correction updates a (district, crop, label)
counter. Before the gate, a label's confidence gets a small additive nudge
proportional to its net confirmations in that district, capped at
PRIOR_MAX_BIAS, and the guesses are re-ranked by it.

What the nudge may do is decide which of two close guesses is asked about
first, and make the gate more careful (a label experts keep correcting is
pushed down). What it may not do is make the gate more confident: gate.decide
takes a favourable nudge off again before comparing a confidence with FLOOR,
GATE or a class's own bar, and judges a gap on the smaller of the nudged and
the model's own. An addition alone could not promise that — 0.91 plus 0.05
clears a 0.95 bar — so the promise is kept where the bars are compared.

This is not fine-tuning and not reinforcement learning. It is inspectable
arithmetic, and the bias applied is returned with every diagnosis.
"""

from __future__ import annotations

from dataclasses import replace

from app.config import PRIOR_FULL_COUNT, PRIOR_MAX_BIAS
from app.engine.gate import Prediction, TopK


def bias_for(confirmed: int, corrected: int) -> float:
    net = (confirmed - corrected) / PRIOR_FULL_COUNT
    return PRIOR_MAX_BIAS * max(-1.0, min(1.0, net))


def apply_prior(topk: TopK, counts: dict[str, tuple[int, int]]) -> TopK:
    if not counts:
        return topk
    biased: list[Prediction] = []
    applied: dict[str, float] = {}
    for p in topk.predictions:
        c = counts.get(p.target)
        b = bias_for(*c) if c else 0.0
        if b:
            applied[p.target] = round(b, 4)
        biased.append(Prediction(p.target, min(1.0, max(0.0, p.confidence + b))))
    biased.sort(key=lambda p: p.confidence, reverse=True)
    return replace(topk, predictions=biased, prior_bias=applied)
