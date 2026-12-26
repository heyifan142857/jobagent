"""Independent synthetic retrieval suite. No network without explicit opt-in."""

import argparse
import json
import math
import tempfile
import time
from pathlib import Path
from statistics import mean

from app.config import Settings
from app.rag.embeddings import SiliconFlowEmbeddingProvider
from app.rag.management import physical_collection_name
from app.rag.retriever import KnowledgeRetriever
from app.rag.types import TextChunk

from .metrics import ranking

DATA = Path(__file__).resolve().parents[2] / "eval/rag"


def dataset():
    corpus = json.loads((DATA / "corpus.json").read_text(encoding="utf8"))
    rows = [json.loads(line) for line in (DATA / "cases.jsonl").read_text(encoding="utf8").splitlines()]
    families = {}
    cases = []
    for idx, row in enumerate(rows):
        family = row["family"]
        if row["id"] != f"rag-{idx + 1:03d}" or families.setdefault(family, row["split"]) != row["split"]:
            raise ValueError("Invalid case order or split leakage")
        if row["split"] != split_for(family):
            raise ValueError("Unexpected split")
        cases.append((row["category"], row["query"], row["grades"], family))
    if len(corpus) != 200 or len(cases) != 100:
        raise ValueError("Invalid benchmark size")
    return corpus, cases


def split_for(family):
    return ("dev", "dev", "dev", "calibration", "test")[family % 5]


def fit_local(retriever, cases):
    """Fit only on development topics, never on calibration or test examples."""
    import numpy as np
    from scipy.optimize import minimize

    from app.rag.rerankers import LocalReranker

    features, labels = [], []
    model = LocalReranker()
    retriever.settings.rag_strategy = "hybrid"
    retriever.settings.rag_dense_only_min = 0.0
    retriever.settings.rag_reranker = "off"
    for category, q, grades, family in cases:
        if split_for(family) != "dev" or category == "isolation":
            continue
        hits = retriever.search(q, collection="public-bench", top_k=20)
        features.extend(model.features(q, hits))
        labels.extend(int(h.document_id in grades) for h in hits)
    x, y = np.array(features), np.array(labels)

    def loss(weights):
        logits = x @ weights
        return (np.logaddexp(0, logits) - y * logits).sum() + 0.25 * weights[1:] @ weights[1:]

    result = minimize(loss, np.zeros(x.shape[1]), method="L-BFGS-B")
    if not result.success:
        raise RuntimeError(result.message)
    print(tuple(round(float(v), 6) for v in result.x))
    return {"weights": result.x.tolist()}


def run(path, real=False, remote=False, fit=False):
    corpus, cases = dataset()
    cfg = (
        Settings(_env_file=None, RAG_CHROMA_DIR=path, SILICONFLOW_API_KEY="")
        if not (real or remote)
        else Settings(RAG_CHROMA_DIR=path)
    )
    if (real or remote) and not cfg.siliconflow_api_key:
        raise ValueError("Explicit model runs require SILICONFLOW_API_KEY")
    queries = [q for _, q, _, _ in cases]
    texts = list(corpus.values()) + queries
    if real:
        provider = SiliconFlowEmbeddingProvider(cfg)
        vectors = {}
        for i in range(0, len(texts), 32):
            batch = texts[i : i + 32]
            vectors.update(zip(batch, provider.embed_texts(batch), strict=True))
    else:
        vocab = sorted(set("".join(texts).casefold()))
        vectors = {t: [float(ch in t.casefold()) for ch in vocab] + [0.01] for t in texts}

    class Cached:
        def embed_query(self, query):
            return vectors[query]

    retriever = KnowledgeRetriever(cfg, embedding_provider=Cached())

    def insert(name, docs):
        chunks = [TextChunk(k, k, v, "", "", "", "", 1, 1, {"doc_id": k}) for k, v in docs.items()]
        retriever.store.upsert_chunks(name, chunks, [vectors[c.text] for c in chunks])

    insert("public-bench", corpus)
    for category, q, _, family in cases:
        if category != "isolation":
            continue
        i = family - 50
        for owner in ("mine", "foreign"):
            insert(physical_collection_name(f"cv{i}", owner, settings=cfg), {f"{owner}-{i}": q})
    if fit:
        return fit_local(retriever, cases)
    runs = [("dense", "off"), ("sparse", "off"), ("hybrid", "off"), ("hybrid", "local")]
    if remote:
        runs.append(("hybrid", "remote"))
    results = {}
    threshold = cfg.rag_dense_only_min
    runs.append(("hybrid", "guard"))
    for strategy, mode in runs:
        cfg.rag_dense_only_min = threshold if mode in ("guard", "local", "remote") else 0.0
        cfg.rag_strategy, cfg.rag_reranker = strategy, ("off" if mode == "guard" else mode)
        rows = []
        for idx, (category, query, grades, family) in enumerate(cases):
            private = category == "isolation"
            name = (
                physical_collection_name(f"cv{family - 50}", "mine", settings=cfg)
                if private
                else "public-bench"
            )
            start = time.perf_counter()
            hits = retriever.search(query, collection=name, top_k=5)
            elapsed = (time.perf_counter() - start) * 1000
            ids = list(dict.fromkeys(h.document_id for h in hits))
            if private and (any(h.collection != name for h in hits) or set(ids) - grades.keys()):
                raise AssertionError("Private retrieval crossed account boundary")
            metrics = ranking(ids, grades)
            split = split_for(family)
            rows.append(
                dict(
                    id=f"rag-{idx + 1:03d}",
                    split=split,
                    category=category,
                    query=query,
                    expected=grades,
                    ids=ids,
                    metrics=metrics,
                    ms=round(elapsed, 3),
                    trace=retriever.trace,
                )
            )

        def summary(group):
            times = sorted(r["ms"] for r in group)
            keys = sorted({key for r in group for key in r["metrics"]})
            scores = {k: round(mean(r["metrics"][k] for r in group if k in r["metrics"]), 4) for k in keys}
            return dict(
                n=len(group),
                p95_ms=times[math.ceil(0.95 * len(times)) - 1],
                degraded=sum(bool(r["trace"]["failures"]) for r in group),
                **scores,
            )

        report = {"all": summary(rows)}
        for field in ("category", "split"):
            for key in sorted({r[field] for r in rows}):
                report[key] = summary([r for r in rows if r[field] == key])
        for label, degraded in (("normal", False), ("degraded", True)):
            subset = [r for r in rows if bool(r["trace"]["failures"]) == degraded]
            if subset:
                report[label] = summary(subset)
        results[strategy + "-" + mode] = dict(summary=report, rows=rows)
        print(strategy, mode, report["all"])
    return {
        "embedding": cfg.siliconflow_embedding_model if real else "character-presence",
        "remote_model": cfg.rag_rerank_model if remote else None,
        "semantic_only_min": threshold,
        "threshold": cfg.rag_rerank_min,
        "remote_rank_weight": cfg.rag_remote_rank_weight,
        "depth": cfg.rag_candidates,
        "rrf_k": cfg.rag_rrf_k,
        "runs": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fit", action="store_true")
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("logs/rag-benchmark.json"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        results = run(folder, args.real, args.remote, args.fit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
