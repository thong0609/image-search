"""Evaluate local routing against dev labels; no LLM, embeddings, or image retrieval."""

import argparse
import time
from collections import Counter
from pathlib import Path

import numpy as np

from image_search.adapters.postgres.database import create_database_engine
from image_search.config import get_settings
from image_search.files import file_hash, read_jsonl, write_json, write_jsonl
from image_search.library import Library
from image_search.planner.heuristic import VERSION
from image_search.search import SearchService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("Output exists; choose a new directory")
    queries = [q for q in read_jsonl(args.queries) if q["split"] == "dev"]
    if not queries:
        parser.error("No dev queries")
    settings = get_settings()
    database = create_database_engine(settings)
    service = SearchService(settings.storage_root / "thumbnails")
    service.library = Library(database, settings.auth_private_key)
    try:
        started = time.perf_counter()
        service.load(False)  # Read the published snapshot; do not load an embedding model.
        startup = time.perf_counter() - started
        rows = []
        for query in queries:
            started = time.perf_counter()
            decision = service.local_planner.decide(query["text"])
            elapsed = (time.perf_counter() - started) * 1000
            rows.append(
                {
                    "query_id": query["query_id"],
                    "text": query["text"],
                    "expected_type": query["type"],
                    **decision.metadata(),
                    "latency_ms": elapsed,
                    "plan": decision.plan.model_dump(mode="json") if decision.plan else None,
                }
            )
        accepted = [r for r in rows if r["plan"]]
        report = {
            "queries": len(rows),
            "accepted": len(accepted),
            "fallback": len(rows) - len(accepted),
            "accepted_type_mismatches": [
                r["query_id"] for r in accepted if r["plan"]["query_type"] != r["expected_type"]
            ],
            "by_type": {
                kind: {
                    "total": sum(r["expected_type"] == kind for r in rows),
                    "accepted": sum(r["expected_type"] == kind for r in accepted),
                }
                for kind in sorted({q["type"] for q in queries})
            },
            "reasons": dict(Counter(r["reason"] for r in rows)),
            "local_decision_ms": {
                f"p{n}": float(np.percentile([r["latency_ms"] for r in rows], n))
                for n in (50, 90, 95)
            },
        }
        write_jsonl(args.output_dir / "routes.jsonl", rows)
        write_json(args.output_dir / "report.json", report)
        write_json(
            args.output_dir / "run.json",
            {
                "version": VERSION,
                "queries_sha256": file_hash(args.queries),
                "code_sha256": {
                    name: file_hash(Path("src/image_search/planner") / name)
                    for name in ("heuristic.py", "local_text.py", "draft.py")
                },
                "graph_hash": service.engine.graph_store.graph_hash,
                "startup_seconds": startup,
                "paid_calls": 0,
                "scope": "local decision only; no LLM, embedding, retrieval or HTTP",
                "quality_limit": "type agreement does not prove semantic correctness",
            },
        )
        print(report)
    finally:
        service.close()
        database.dispose()


if __name__ == "__main__":
    main()
