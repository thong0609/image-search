import argparse
import collections
import json
import random
import time
from pathlib import Path

from qdrant_client import models

from image_search.adapters.postgres.database import create_database_engine
from image_search.adapters.qdrant.vectors import read_metadata
from image_search.config import get_settings
from image_search.library import Library
from image_search.planner.local_graph import LocalGraphRanker, split_request
from image_search.search import SearchService

parser = argparse.ArgumentParser(description="Local graph experiment: no LLM calls")
parser.add_argument("--output-dir", type=Path, required=True)
parser.add_argument(
    "--queries", type=Path, default=Path("var/benchmark-v2-completed-v1/queries.jsonl")
)
parser.add_argument(
    "--answers", type=Path, default=Path("var/benchmark-v2-completed-v1/answers.jsonl")
)
args = parser.parse_args()
p = args.output_dir
p.mkdir(parents=True, exist_ok=False)
s = get_settings()
db = create_database_engine(s)
svc = SearchService(s.storage_root / "thumbnails")
svc.library = Library(db, s.auth_private_key)
qs = [json.loads(line) for line in open(args.queries) if json.loads(line)["split"] == "dev"]
random.Random(42).shuffle(qs)
answers = {r["query_id"]: r for r in map(json.loads, open(args.answers))}
assert not (p / "results.jsonl").exists()
try:
    svc.load(True)
    graph = svc.engine.graph_store
    ranker = LocalGraphRanker(graph.artifact)
    client = svc.engine.vector_store.client
    collection = graph.settings.registry_collection
    metadata = read_metadata(client, collection)
    if (
        metadata.get("processor_sha256") != svc.encoder.index["processor_sha256"]
        or metadata.get("dimensions") != svc.encoder.dimensions
    ):
        raise ValueError("Published registry and query encoder are incompatible")
    print("COLLECTION", collection, flush=True)
    gold_scopes = collections.defaultdict(set)
    for payload in svc.engine.vector_store.payloads.values():
        for r in payload["records"]:
            gold_scopes[r["image_id"]].add(r["entity_id"])
    svc.encoder.encode_texts(["ảnh"])
    rows = []
    for i, q in enumerate(qs, 1):
        t = time.perf_counter()
        request = split_request(q["text"])
        decision = svc.local_planner.decide(q["text"])
        texts = [request.image_text, request.scope_text or request.image_text]
        vectors, details = svc.encoder.encode_texts(texts)
        found = client.query_points(
            collection,
            query=vectors[1].tolist(),
            limit=30,
            query_filter=models.Filter(
                must=[
                    models.FieldCondition(
                        key="registry_kind", match=models.MatchValue(value="entities")
                    )
                ]
            ),
            with_payload=True,
            with_vectors=False,
        ).points
        candidates = ranker.rank(texts[1], [(r.payload["id"], r.score) for r in found])
        groups = []
        if decision.plan:
            steps = decision.plan.steps
            step_vectors, _ = svc.encoder.encode_texts([step.search_text for step in steps])
            for step, v in zip(steps, step_vectors, strict=True):
                scope = None
                if step.entity_mention:
                    ids = graph.named(step.entity_mention)
                    # named() returns graph entities, convert canonical IDs to source scopes.
                    scope = graph.source_ids({r["entity_id"] for r in ids}) if ids else None
                groups.append(
                    {
                        "results": svc.engine.search(
                            step.search_text, v, "hybrid", 20, entity_ids=scope
                        )
                    }
                )
        else:
            scopes = {r["entity_id"] for r in candidates[:3]} if candidates else None
            groups = [
                {
                    "results": svc.engine.search(
                        request.image_text, vectors[0], "hybrid", 20, entity_ids=scopes
                    )
                }
            ]
        elapsed = (time.perf_counter() - t) * 1000
        gold = set().union(
            *(
                gold_scopes[iid]
                for target in answers[q["query_id"]]["targets"]
                for iid in target["image_ids"]
            )
        )
        image_gold = {
            iid for target in answers[q["query_id"]]["targets"] for iid in target["image_ids"]
        }
        predicted = [r["image_id"] for group in groups for r in group["results"]]
        row = {
            "query_id": q["query_id"],
            "text": q["text"],
            "type": q["type"],
            "request": vars(request),
            "candidates": candidates,
            "gold_scopes": sorted(gold),
            "place_hit1": bool(gold & {r["entity_id"] for r in candidates[:1]}),
            "place_hit5": bool(gold & {r["entity_id"] for r in candidates}),
            "image_hit20": bool(image_gold & set(predicted[:20])),
            "latency_ms": elapsed,
            "groups": groups,
            "truncation": details,
            "route": "heuristic" if decision.plan else "local_graph",
        }
        rows.append(row)
        with (p / "results.jsonl").open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(
            i,
            q["query_id"],
            row["route"],
            row["place_hit1"],
            row["place_hit5"],
            round(elapsed),
            flush=True,
        )
    (p / "run.json").write_text(
        json.dumps(
            {
                "graph_hash": graph.graph_hash,
                "registry_collection": collection,
                "paid_calls": 0,
                "workers": 1,
                "query_cache": False,
                "scope": (
                    "local routing + graph evidence + image embedding/hybrid; "
                    "excludes startup, HTTP, hydration; no visibility filter"
                ),
                "limitations": (
                    "multi-target image metric is simple flattened hit20, "
                    "not benchmark recall; gold scopes inferred from active images"
                ),
            },
            indent=2,
        )
    )
finally:
    svc.close()
    db.dispose()
