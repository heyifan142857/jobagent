"""Replay frozen real-model predictions against both sets of relevance judgments."""

import json
from statistics import mean

from .metrics import ranking
from .rag_benchmark import DATA, dataset


def predictions(row):
    yield "rrf", row["ids"][:5]
    for model in ("local", "remote"):
        ordered = sorted(zip(row["ids"], row[model], strict=True), key=lambda pair: -pair[1])
        yield model + "_old", [doc for doc, score in ordered if score >= 0.15][:5]
        yield model + "_sort", [doc for doc, _ in ordered[:5]]
    yield from row["new"].items()


def audit():
    corpus, cases = dataset()
    review = json.loads((DATA / "review-v2.json").read_text(encoding="utf8"))
    rows = (DATA / "paired.jsonl").read_text(encoding="utf8").splitlines()
    groups = {}
    for idx, (case, line) in enumerate(zip(cases, rows, strict=True), 1):
        category, query, grades, family = case
        row = json.loads(line)
        key = f"rag-{idx:03d}"
        if row["id"] != key or row["query"] != query:
            raise ValueError(key)
        revised = review.pop(key, {"grades": grades})["grades"]
        if revised != grades and (
            not revised or revised.keys() - corpus.keys() or not grades or category == "isolation"
        ):
            raise ValueError(key)
        for version, labels in (("original", grades), ("reviewed", revised)):
            subsets = ["all"]
            if grades and category != "isolation":
                subsets.extend(["public", "public_" + row["split"]])
            for mode, ids in predictions(row):
                metrics = ranking(ids, labels)
                if labels:
                    metrics["empty"] = int(not ids)
                for subset in subsets:
                    group = groups.setdefault(version + "_" + subset, {}).setdefault(mode, {})
                    for name, value in metrics.items():
                        group.setdefault(name, []).append(value)
    if review:
        raise ValueError("Unknown case in review")
    return {
        key: {
            mode: {
                name: sum(values) if name == "empty" else round(mean(values), 4)
                for name, values in metrics.items()
            }
            for mode, metrics in modes.items()
        }
        for key, modes in groups.items()
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
