"""Baseline 2: classic machine learning (TF-IDF + logistic regression).

- TF-IDF on character n-grams: works for Chinese (no word segmentation needed)
  and English at the same time.
- Logistic regression: a simple, well-understood linear classifier that also
  gives a probability we can use as "confidence".

It is trained on TEMPLATE-generated tickets (data_gen.generate_training_set),
because we have no real labelled history. The evaluation then shows what usually
happens in practice: near-perfect on data that looks like the training data,
much worse on real, messy text. That gap is the lesson.
"""

from __future__ import annotations

import inspect
import time
from typing import Iterable

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from .base import Prediction

# scikit-learn 1.10 renamed the regularisation knob from C to alpha (= 1/C).
# Support both so the project installs cleanly on old and new versions.
_REGULARISATION = 4.0
_LR_KWARGS = (
    {"alpha": 1.0 / _REGULARISATION}
    if "alpha" in inspect.signature(LogisticRegression.__init__).parameters
    else {"C": _REGULARISATION}
)


class TfidfClassifier:
    name = "tfidf_logreg"

    def __init__(self) -> None:
        self.pipeline = Pipeline(
            [
                ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 3), sublinear_tf=True, min_df=2)),
                ("clf", LogisticRegression(max_iter=3000, **_LR_KWARGS)),
            ]
        )
        self._fitted = False

    @staticmethod
    def _text(title: str, body: str) -> str:
        return f"{title} {title} {body}".lower()  # title twice = more weight

    def fit(self, rows: Iterable[dict]) -> "TfidfClassifier":
        rows = list(rows)
        self.pipeline.fit([self._text(r["title"], r["body"]) for r in rows], [r["category"] for r in rows])
        self._fitted = True
        return self

    def predict(self, title: str, body: str) -> Prediction:
        if not self._fitted:
            raise RuntimeError("call fit() first")
        t0 = time.perf_counter()
        proba = self.pipeline.predict_proba([self._text(title, body)])[0]
        classes = self.pipeline.classes_
        i = int(proba.argmax())
        return Prediction(
            str(classes[i]),
            round(float(proba[i]), 3),
            extra={"top3": sorted(zip(classes, proba.round(3)), key=lambda x: -x[1])[:3]},
            latency_ms=(time.perf_counter() - t0) * 1000,
        )
