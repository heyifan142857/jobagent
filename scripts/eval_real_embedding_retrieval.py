"""Real BGE-M3 (SiliconFlow) retrieval diagnostic on the public 30-case RAG benchmark.

Uses app.rag.retriever.KnowledgeRetriever and SiliconFlowEmbeddingProvider directly in an
isolated temporary Chroma directory. Does not modify jobagent_eval (worker.py keeps its
fixed-character baseline for reproducibility) or touch the production Chroma DB.

Usage (from repo root):
    python scripts/eval_real_embedding_retrieval.py --out eval/runs/real-embedding-bge
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent-service"

import sys

sys.path.insert(0, str(AGENT_DIR))

from app.config import Settings
from app.rag.embeddings import SiliconFlowEmbeddingProvider
from app.rag.retriever import KnowledgeRetriever
from app.rag.types import TextChunk
from dotenv import dotenv_values
from jobagent_eval.metrics import ranking


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=ROOT / "eval/runs/real-embedding-bge"
    )
    parser.add_argument("--thresholds", default="0.0,0.30,0.35,0.40,0.45,0.50")
    args = parser.parse_args()

    env = dotenv_values(AGENT_DIR / ".env", interpolate=False)
    if not env.get("SILICONFLOW_API_KEY"):
        raise SystemExit("SILICONFLOW_API_KEY missing in agent-service/.env")
    model_name = env.get("SILICONFLOW_EMBEDDING_MODEL") or "BAAI/bge-m3"

    with tempfile.TemporaryDirectory() as tmp_chroma:
        base_settings = Settings(
            _env_file=None,
            SILICONFLOW_API_KEY=env["SILICONFLOW_API_KEY"],
            SILICONFLOW_BASE_URL=env.get("SILICONFLOW_BASE_URL")
            or "https://api.siliconflow.cn/v1",
            SILICONFLOW_EMBEDDING_MODEL=model_name,
            SILICONFLOW_EMBEDDING_DIMENSIONS=int(
                env.get("SILICONFLOW_EMBEDDING_DIMENSIONS") or 0
            ),
            RAG_CHROMA_DIR=tmp_chroma,
            RAG_ENABLED=True,
            RAG_STRATEGY="dense",
            RAG_MIN_SCORE=0.0,
        )
        provider = SiliconFlowEmbeddingProvider(base_settings)
        corpus = json.loads(
            (ROOT / "eval/public/corpus.json").read_text(encoding="utf-8")
        )
        lines = (
            (ROOT / "eval/public/cases.jsonl").read_text(encoding="utf-8").splitlines()
        )
        r_cases = [
            json.loads(line)
            for line in lines
            if line.strip() and json.loads(line)["suite"] == "retrieval"
        ]
        assert len(r_cases) == 30

        doc_ids = sorted(corpus)
        doc_texts = [corpus[k] for k in doc_ids]
        queries = [c["turns"][0] for c in r_cases]
        doc_vecs = provider.embed_texts(doc_texts)
        q_vecs = provider.embed_texts(queries)
        dim = len(doc_vecs[0])

        class CachedQueries:
            vectors = dict(zip(queries, q_vecs))

            def embed_query(self, query):
                return self.vectors[query]

        retriever = KnowledgeRetriever(
            settings=base_settings, embedding_provider=CachedQueries()
        )
        chunks = [
            TextChunk(k, k, corpus[k], k, "", "", "", 1, 1, {"doc_id": k, "title": k})
            for k in doc_ids
        ]
        retriever.store.upsert_chunks("benchmark_bge", chunks, doc_vecs)

        results_by_t = {t: [] for t in [float(x) for x in args.thresholds.split(",")]}
        for t, rows_out in results_by_t.items():
            base_settings.rag_min_score = t
            for q, c in zip(queries, r_cases):
                hits = retriever.search(q, collection="benchmark_bge", top_k=5)
                ids = [h.id for h in hits]
                rk = ranking(ids, c["expect"]["docs"])
                passed = rk.get("abstain", rk.get("recall@5")) == 1
                rows_out.append({"id": c["id"], "docs": ids, "pass": passed, **rk})

        summary = {}
        for t, rows in results_by_t.items():
            n = len(rows)
            summary[f"{t:.2f}"] = {
                "pass": sum(r["pass"] for r in rows),
                "total": n,
                "pass_rate": sum(r["pass"] for r in rows) / n,
                "recall@5": sum(r.get("recall@5", 0) for r in rows)
                / sum(1 for r in rows if "recall@5" in r)
                if any("recall@5" in r for r in rows)
                else None,
                "abstain": sum(r.get("abstain", 0) for r in rows)
                / sum(1 for r in rows if "abstain" in r)
                if any("abstain" in r for r in rows)
                else None,
            }

        # Distribution of top-1 cosine similarity for positive vs negative queries
        pos_top1 = []
        neg_top1 = []
        for q, vec, c in zip(queries, q_vecs, r_cases):
            hits = retriever.store.query("benchmark_bge", vec, top_k=5, min_score=0.0)
            if not c["expect"]["docs"]:
                neg_top1.append(
                    (c["id"], c["turns"][0], round(hits[0].score, 4) if hits else None)
                )
            else:
                pos_top1.append((c["id"], round(hits[0].score, 4) if hits else None))

        out = args.out.resolve()
        out.mkdir(parents=True, exist_ok=True)
        payload = {
            "embedding_provider": "SiliconFlow",
            "model": model_name,
            "dimension": dim,
            "note": "Diagnostic with real BGE-M3 embeddings and temporary Chroma; threshold sweep is post-hoc calibration on public 30 cases, not a blind holdout score. jobagent_eval unchanged.",
            "summary_by_min_score": summary,
            "positive_top1_scores_min": min(s for _, s in pos_top1 if s is not None),
            "positive_top1_scores_max": max(s for _, s in pos_top1 if s is not None),
            "negative_top1_scores": sorted(neg_top1, key=lambda x: -(x[2] or 0)),
            "threshold_details": {f"{t:.2f}": rows for t, rows in results_by_t.items()},
        }
        (out / "bge-results.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines_out = [
            f"# Real embedding retrieval ({model_name}, dim={dim})",
            "",
            "| min_score | pass/30 | Recall@5 | abstain |",
            "|---:|---:|---:|---:|",
        ]
        for k, v in summary.items():
            r5 = f"{v['recall@5']:.3f}" if v["recall@5"] is not None else "-"
            ab = f"{v['abstain']:.3f}" if v["abstain"] is not None else "-"
            lines_out.append(f"| {k} | {v['pass']}/30 | {r5} | {ab} |")
        lines_out += [
            "",
            f"Positive top-1 cosine range: {payload['positive_top1_scores_min']} .. {payload['positive_top1_scores_max']}",
            f"Negative top-1 scores: {payload['negative_top1_scores']}",
        ]
        (out / "summary.md").write_text("\n".join(lines_out) + "\n", encoding="utf-8")
        print("\n".join(lines_out), flush=True)


if __name__ == "__main__":
    main()
