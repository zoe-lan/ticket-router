"""Common interface for every "ticket understanding" method (v2).

Whatever the method (keyword rules, classic ML, an LLM), it takes raw ticket text
and returns a Prediction. The router does not care which one produced it, so we
can swap methods and compare them fairly on the same evaluation set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol


@dataclass
class Prediction:
    category: Optional[str]  # None = "I don't know" (abstain) -> TA triages by hand
    confidence: float = 0.0  # 0..1, how sure the method claims to be
    language: Optional[str] = None
    summary: Optional[str] = None
    extra: dict = field(default_factory=dict)  # method-specific details (secondary category, error codes, ...)
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached: bool = False
    error: Optional[str] = None


class TicketClassifier(Protocol):
    name: str

    def predict(self, title: str, body: str) -> Prediction: ...


class OracleClassifier:
    """Cheats by reading the true label. Only for demos and as an upper bound."""

    name = "oracle"

    def __init__(self, labels: dict[tuple[str, str], str]) -> None:
        self.labels = labels

    def predict(self, title: str, body: str) -> Prediction:
        return Prediction(self.labels.get((title, body)), confidence=1.0)
