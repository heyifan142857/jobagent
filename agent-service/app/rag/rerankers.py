"""Pointwise relevance scoring. Remote inference is always opt-in."""

import math
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Protocol

import httpx

from .tokenization import tokens
from .types import KnowledgeHit


class Reranker(Protocol):
    def scores(self, query: str, hits: list[KnowledgeHit]) -> list[float]: ...


class LocalReranker:
    """Small local linear relevance model on query/document interaction features."""

    def features(self, query, hits):
        words = set(tokens(query))
        exact = {w for w in words if w.isascii()}
        out = []
        for hit in hits:
            title = set(tokens(hit.title))
            body = f"{hit.title} {hit.section} {hit.text}"
            found = set(tokens(body))
            coverage = len(words & found) / max(1, len(words))
            tech = len(exact & found) / len(exact) if exact else coverage
            match = SequenceMatcher(None, query.casefold(), body[:1600].casefold(), autojunk=False)
            phrase = match.find_longest_match().size / max(1, len(query))
            heading = len(words & title) / max(1, len(words))
            out.append((1, coverage, tech, phrase, heading, 1 / (1 + len(out))))
        return out

    def scores(self, query, hits):
        from .rank_weights import WEIGHTS

        return [
            1 / (1 + math.exp(-sum(w * x for w, x in zip(WEIGHTS, row, strict=True))))
            for row in self.features(query, hits)
        ]


class RemoteReranker:
    def __init__(self, settings):
        self.settings = settings

    def scores(self, query, hits):
        s = self.settings
        if not s.siliconflow_api_key:
            raise ValueError("Missing reranker credentials")
        response = httpx.post(
            s.siliconflow_base_url.rstrip("/") + "/rerank",
            headers={"Authorization": f"Bearer {s.siliconflow_api_key}"},
            json={
                "model": s.rag_rerank_model,
                "query": query,
                "documents": [f"{h.title}\n{h.text}" for h in hits],
                "top_n": len(hits),
            },
            timeout=s.rag_rerank_timeout,
        )
        response.raise_for_status()
        results = response.json()["results"]
        indexed = {r["index"]: float(r["relevance_score"]) for r in results}
        if len(results) != len(hits) or set(indexed) != set(range(len(hits))):
            raise ValueError("Invalid reranker response")
        return [indexed[i] for i in range(len(hits))]


def rerank(query, hits, model: Reranker, threshold, *, weight=1.0):
    """Gate the query once, then blend retrieval and model ranks without mixing score scales."""
    scores = model.scores(query, hits)
    if len(scores) != len(hits) or not all(math.isfinite(v) and 0 <= v <= 1 for v in scores):
        raise ValueError("Invalid relevance scores")
    if not scores or max(scores) < threshold:
        return []
    order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
    if weight == 1:
        return [replace(hits[i], score=scores[i]) for i in order]
    # Weighted reciprocal ranks with k=5 to emphasize the first few positions.
    ranks = {idx: rank for rank, idx in enumerate(order, 1)}
    fused = [
        replace(hit, score=(1 - weight) / (6 + i) + weight / (5 + ranks[i]))
        for i, hit in enumerate(hits)
    ]
    return sorted(fused, key=lambda h: h.score, reverse=True)
