from dataclasses import replace


def reciprocal_rank_fusion(rankings, k):
    """Fuse independent ranks, retaining one citation per collection and chunk."""
    scores, hits = {}, {}
    for ranking in rankings:
        seen = set()
        for rank, hit in enumerate(ranking, 1):
            key = hit.collection, hit.id
            if key in seen:
                continue
            seen.add(key)
            hits.setdefault(key, hit)
            scores[key] = scores.get(key, 0) + 1 / (k + rank)
    return [replace(hits[key], score=scores[key]) for key in sorted(scores, key=scores.get, reverse=True)]
