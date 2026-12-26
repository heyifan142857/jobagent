from dataclasses import replace

import bm25s

from .tokenization import tokens
from .types import KnowledgeHit


class SparseIndex:
    def __init__(self, hits: list[KnowledgeHit]):
        self.hits = hits
        self.bm = bm25s.BM25()
        if hits:
            self.bm.index(
                [tokens(f"{h.title} {h.section} {h.text}") or ["<empty>"] for h in hits], show_progress=False
            )

    def search(self, query, limit):
        words = tokens(query)
        if not words or not self.hits:
            return []
        scores = self.bm.get_scores(words)
        return [
            replace(self.hits[i], score=float(scores[i]))
            for i in scores.argsort(kind="stable")[::-1][:limit]
            if scores[i] > 0
        ]


def snapshot(collection):
    rows = collection.get(include=["documents", "metadatas"])
    hits = []
    for key, body, meta in zip(rows["ids"], rows["documents"], rows["metadatas"]):
        meta = meta or {}
        hits.append(
            KnowledgeHit(
                key,
                meta.get("doc_id", key),
                meta.get("title", ""),
                meta.get("section", ""),
                body,
                meta.get("url", ""),
                0,
                collection.name,
                meta,
            )
        )
    return SparseIndex(hits)
