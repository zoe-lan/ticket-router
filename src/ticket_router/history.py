"""A searchable history of solved tickets ("who solved something like this before?").

We build it from a short simulation run (synthetic, like everything else), then
index the text with TF-IDF character n-grams. Character n-grams work for Chinese
and English without a word segmenter, need no API key, and are easy to explain.
In production this is where embeddings + a vector store would go.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .config import AppConfig
from .data_gen import generate_tickets
from .models import Engineer
from .simulation import run_simulation
from .strategies import make_strategy


@dataclass
class PastTicket:
    id: str
    title: str
    body: str
    category: str
    resolver: str
    minutes: float
    handed_on: bool


class HistoryIndex:
    def __init__(self, items: list[PastTicket]) -> None:
        self.items = items
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 3), sublinear_tf=True, min_df=1)
        self.matrix = self.vectorizer.fit_transform([f"{p.title} {p.body}".lower() for p in items]) if items else None

    @classmethod
    def build(cls, team: list[Engineer], cfg: AppConfig, days: int = 5, seed: int = 2024) -> "HistoryIndex":
        sim_cfg = replace(cfg.sim, days=days)
        result = run_simulation(team, make_strategy("weighted", engine=cfg.engine()), sim_cfg, seed)
        text = {st.ticket.id: st.ticket for st in generate_tickets(sim_cfg, seed)}
        items = []
        for r in result.records:
            if r.resolved_at is None:
                continue
            t = text[r.ticket_id]
            items.append(PastTicket(f"H-{r.ticket_id}", t.title, t.body, r.true_category, r.assignees[-1],
                                    round(r.resolved_at - (r.first_start_at or r.created_at)), r.escalations > 0))
        return cls(items)

    def similar(self, text: str, k: int = 5) -> list[tuple[PastTicket, float]]:
        if self.matrix is None:
            return []
        sims = cosine_similarity(self.vectorizer.transform([text.lower()]), self.matrix)[0]
        best = sims.argsort()[::-1][:k]
        return [(self.items[i], float(sims[i])) for i in best]
