"""Bridge between v2 evaluation and the v1 simulator.

A confusion matrix says, for each TRUE category, how often a classifier predicted
each category (or abstained). We replay those mistakes inside the simulator: when
a ticket of true category X arrives, we draw what the router "sees" from row X.

That answers the business question behind the accuracy numbers:
"If the classifier is 85% accurate, what happens to wait time and reassignments?"
"""

from __future__ import annotations

import random
from typing import Optional

from ..taxonomy import CATEGORY_CODES

NONE_LABEL = "none"  # column used for "abstained / unknown"


class ConfusionNoise:
    def __init__(self, matrix: dict[str, dict[str, int]]) -> None:
        self.rows: dict[str, tuple[list[str], list[float]]] = {}
        for true_cat in CATEGORY_CODES:
            row = matrix.get(true_cat, {})
            total = sum(row.values())
            if total == 0:  # no evidence: assume correct
                self.rows[true_cat] = ([true_cat], [1.0])
            else:
                labels = list(row)
                self.rows[true_cat] = (labels, [row[k] / total for k in labels])

    def __call__(self, true_category: str, rng: random.Random) -> Optional[str]:
        labels, probs = self.rows[true_category]
        pred = rng.choices(labels, weights=probs, k=1)[0]
        return None if pred == NONE_LABEL else pred


def perfect_noise() -> ConfusionNoise:
    return ConfusionNoise({c: {c: 1} for c in CATEGORY_CODES})


def always_unknown() -> ConfusionNoise:
    """Every ticket needs a human to categorise it (the manual TA process)."""
    return ConfusionNoise({c: {NONE_LABEL: 1} for c in CATEGORY_CODES})
