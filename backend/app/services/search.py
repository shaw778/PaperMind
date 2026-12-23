from __future__ import annotations

import threading
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


class SemanticSearchIndex:
    """
    Lightweight local semantic vector index using TF-IDF (word + bigram) cosine similarity.
    Zero external API dependencies; designed with a swappable interface for OpenAI/pgvector embeddings.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._doc_ids: list[str] = []
        self._vectorizer: TfidfVectorizer | None = None
        self._matrix: Any = None

    def rebuild(self, docs: list[dict[str, Any]]) -> int:
        with self._lock:
            self._doc_ids = []
            corpus: list[str] = []
            for d in docs:
                parts = [
                    str(d.get("filename") or ""),
                    str(d.get("invoice_number") or ""),
                    str(d.get("supplier_name") or ""),
                    str(d.get("customer_name") or ""),
                    str(d.get("currency") or ""),
                    str(d.get("raw_text") or ""),
                ]
                combined = " ".join(p for p in parts if p).strip()
                if combined:
                    self._doc_ids.append(d["id"])
                    corpus.append(combined)

            if not corpus:
                self._vectorizer = None
                self._matrix = None
                return 0

            self._vectorizer = TfidfVectorizer(
                stop_words="english",
                ngram_range=(1, 2),
                sublinear_tf=True,
                max_features=8000,
            )
            self._matrix = self._vectorizer.fit_transform(corpus)
            return len(self._doc_ids)

    def query(self, text: str, top_k: int = 20, min_score: float = 0.02) -> list[tuple[str, float]]:
        with self._lock:
            if not text.strip() or self._vectorizer is None or self._matrix is None:
                return []
            q_vec = self._vectorizer.transform([text])
            sims = cosine_similarity(q_vec, self._matrix).flatten()
            ranked_idx = np.argsort(sims)[::-1]
            results: list[tuple[str, float]] = []
            for idx in ranked_idx[:top_k]:
                score = float(sims[idx])
                if score >= min_score:
                    results.append((self._doc_ids[int(idx)], round(score, 4)))
            return results


search_index = SemanticSearchIndex()
