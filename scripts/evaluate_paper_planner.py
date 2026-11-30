"""Evaluate the paper fallback on a benchmark split; no paid calls, no graph writes.

Variants: baseline (whole-query hybrid), heuristic (production local planner, whole query
when it has no plan), graph / places / paper (whole query re-ranked by the fallback's
scopes), integrated (the serving path: heuristic, and the paper fallback in parallel
with retrieval when the heuristic has no plan). Gold answers are read only for scoring.
"""

import argparse
import csv
import json
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch
from evaluate_retrieval import merge_rankings, score_case, summarize

from image_search.adapters.postgres.database import create_database_engine
from image_search.config import get_settings
from image_search.library import Library
from image_search.planner.paper.annotations import LITERALS
from image_search.planner.paper.evaluation import score as interpretation_score
from image_search.planner.paper.evaluation import summarize as interpretation_summary
from image_search.planner.paper.service import PaperFallback, boost
from image_search.search import SearchService


class GenerationView:
    """The serving graph store, planning against another (experimental) generation."""

    def __init__(self, graph, generation):
        self._graph = graph
        self.settings = graph.settings.model_copy(update={"open_generation": generation})

    def __getattr__(self, name):
        return getattr(self._graph, name)


VARIANTS = ("baseline", "heuristic", "graph", "places", "paper", "integrated")


@contextmanager
def fallback_flag(value):
    previous = os.environ.get("IMAGE_SEARCH_PAPER_FALLBACK")
    os.environ["IMAGE_SEARCH_PAPER_FALLBACK"] = "true" if value else "false"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("IMAGE_SEARCH_PAPER_FALLBACK")
        else:
            os.environ["IMAGE_SEARCH_PAPER_FALLBACK"] = previous


def percentiles(values):
    return {f"p{p}": float(np.percentile(values, p)) for p in (50, 90, 95)} if values else {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--benchmark", type=Path, default=Path("var/benchmark-v2-completed-v1"))
    parser.add_argument("--split", default="dev")
    parser.add_argument("--query-type", choices=("single", "multi-target", "multi-hop"))
    parser.add_argument(
        "--gold", type=Path, default=Path("tests/fixtures/paper-gold-dev-multihop.json")
    )
    parser.add_argument("--annotations", type=Path, help="User literals: JSON {name: [literals]}")
    parser.add_argument(
        "--generation", help="Evaluate another graph generation (default: the serving one)"
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    settings = get_settings()
    db = create_database_engine(settings)
    service = SearchService(settings.storage_root / "thumbnails")
    service.library = Library(db, settings.auth_private_key)
    torch.set_num_threads(4)
    rows = []
    try:
        service.load(True)
        engine, graph = service.engine, service.engine.graph_store
        if args.generation:
            graph = GenerationView(graph, args.generation)
        annotations = {k: list(v) for k, v in LITERALS.items()}
        if args.annotations:
            for k, v in json.loads(args.annotations.read_text()).items():
                annotations.setdefault(k, []).extend(v)
        started = time.perf_counter()
        fallback = PaperFallback(
            graph, engine.vector_store.client, engine.catalog, annotations=annotations
        )
        setup_ms = 1000 * (time.perf_counter() - started)
        service.paper, service.paper_pool = fallback, ThreadPoolExecutor(2, "paper-fallback")
        # Keep the evaluated generation; still respect the flag (baseline runs with it off).
        service.paper_fallback = lambda: fallback if service.paper_enabled() else None
        schema = fallback.schema
        with (args.output_dir / "type-corrections.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, ["old", "new", "rule", "name", "id"])
            writer.writeheader()
            for row in sorted(schema["type_corrections"], key=lambda r: (r["new"], r["name"])):
                writer.writerow(row)
        service.encoder.encode_texts(["ảnh"])
        gold = json.loads(args.gold.read_text()) if args.gold.exists() else {}
        queries = [
            q
            for q in map(json.loads, open(args.benchmark / "queries.jsonl"))
            if q["split"] == args.split
            and (args.query_type is None or q["type"] == args.query_type)
        ]
        by_id = {q["query_id"]: q for q in queries}
        answers = {
            a["query_id"]: a for a in map(json.loads, open(args.benchmark / "answers.jsonl"))
        }
        no_llm = patch("image_search.planner.router.make_client", side_effect=AssertionError)
        for q in queries:
            text = q["text"]
            with no_llm, fallback_flag(False):
                started = time.perf_counter()
                baseline = service.retrieve(text, None)
                baseline_ms = 1000 * (time.perf_counter() - started)
                plan = service.local_planner.decide(text).plan
                heuristic = service.retrieve(text, plan) if plan is not None else baseline
            with no_llm, fallback_flag(True):
                # Serving path, timed end to end: planner decision, retrieval, fallback.
                started = time.perf_counter()
                integrated = service.retrieve(text, service.local_planner.decide(text).plan)
                integrated_ms = 1000 * (time.perf_counter() - started)
            started = time.perf_counter()
            tiers, details, trace, graph_scopes, located = fallback.scopes(text)
            paper_ms = 1000 * (time.perf_counter() - started)
            ranked = merge_rankings([g["results"] for g in baseline["groups"]], 50)
            predictions = {
                "baseline": baseline,
                "heuristic": heuristic,
                "graph": {"groups": [{"results": boost(graph, ranked, [graph_scopes])}]},
                "places": {"groups": [{"results": boost(graph, ranked, [located])}]},
                "paper": {"groups": [{"results": boost(graph, ranked, tiers)}]},
                "integrated": integrated,
            }
            row = dict(
                query_id=q["query_id"],
                type=q["type"],
                group=q.get("report_group"),
                text=text,
                heuristic_plan=plan is not None,
                fallback=integrated.get("paper_fallback"),
                details=details,
                baseline_ms=baseline_ms,
                integrated_ms=integrated_ms,
                paper_ms=paper_ms,
                paper_wait_ms=integrated["timing_ms"].get("paper_wait"),
            )
            if q["answerable"] is True:
                row["scores"] = {
                    k: score_case(q, answers[q["query_id"]], p) for k, p in predictions.items()
                }
            if q.get("intent_id") in gold and trace is not None:
                row["interpretation"] = interpretation_score(trace, gold[q["intent_id"]])
            row["_predictions"] = predictions
            rows.append(row)
            with (args.output_dir / "results.jsonl").open("a") as f:
                out = {k: v for k, v in row.items() if not k.startswith("_")}
                f.write(json.dumps(out, ensure_ascii=False, default=str) + "\n")
            print(q["query_id"], details["mode"], round(integrated_ms), flush=True)
        report = {
            "queries": len(rows),
            "paid_calls": 0,
            "schema_reused": schema["reused"],
            "setup_ms": setup_ms,
            "heuristic_plans": sum(r["heuristic_plan"] for r in rows),
            "fallback_modes": dict(Counter(r["details"]["mode"] for r in rows)),
            "spelling_corrections": sum(len(r["details"].get("spelling", [])) for r in rows),
            "quality": {},
            "latency_ms": {},
        }
        for variant in VARIANTS:
            report["quality"][variant] = summarize(
                queries, answers, {r["query_id"]: r["_predictions"][variant] for r in rows}
            )
        subsets = [("all", rows), ("fallback", [r for r in rows if not r["heuristic_plan"]])]
        for name, subset in subsets:
            report["latency_ms"][name] = {
                key: percentiles([r[key] for r in subset if r[key] is not None])
                for key in ("baseline_ms", "integrated_ms", "paper_ms", "paper_wait_ms")
            }
        judged = defaultdict(list)
        for r in rows:
            if "interpretation" in r:
                judged[by_id[r["query_id"]].get("report_group", "-")].append(r["interpretation"])
                judged["all"].append(r["interpretation"])
        report["interpretation"] = {k: interpretation_summary(v) for k, v in judged.items()}
        (args.output_dir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        service.close()
        db.dispose()


if __name__ == "__main__":
    main()
