"""Compare graph generations: size, vocabulary, and gold-triple presence (read-only).

Gold presence: a dev multi-hop gold triple counts as present when a fact in the record of
the correct image connects matching endpoints with a compatible relation group.
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from neo4j import GraphDatabase

from image_search.adapters.postgres.database import create_database_engine
from image_search.config import get_settings
from image_search.graph.settings import GraphSettings
from image_search.library import Library
from image_search.planner.paper.evaluation import compatible, same_endpoint
from image_search.planner.paper.relations import group
from image_search.search import SearchService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("generations", nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--benchmark", type=Path, default=Path("var/benchmark-v2-completed-v1"))
    parser.add_argument(
        "--gold", type=Path, default=Path("tests/fixtures/paper-gold-dev-multihop.json")
    )
    args = parser.parse_args()
    settings = get_settings()
    db = create_database_engine(settings)
    service = SearchService(settings.storage_root / "thumbnails")
    service.library = Library(db, settings.auth_private_key)
    service.load(False)
    image_records = {
        iid: {r["record_id"] for r in rows} for iid, rows in service.engine.catalog.records.items()
    }
    total_records = sum(len(v) for v in image_records.values())
    service.close()
    db.dispose()
    gold = json.loads(args.gold.read_text())
    queries = [
        q
        for q in map(json.loads, open(args.benchmark / "queries.jsonl"))
        if q["split"] == "dev" and q["type"] == "multi-hop" and q.get("report_group") == "canonical"
    ]
    answers = {a["query_id"]: a for a in map(json.loads, open(args.benchmark / "answers.jsonl"))}
    graph = GraphSettings()
    driver = GraphDatabase.driver(
        graph.uri, auth=(graph.username, graph.password.get_secret_value())
    )
    report = {}
    try:
        for generation in args.generations:
            rows = driver.execute_query(
                "MATCH (a:OfflineEntity {generation:$g})-[r]->(b:OfflineEntity {generation:$g}) "
                "WHERE r.predicate_id IS NOT NULL RETURN a.name AS a, type(r) AS rel, "
                "b.name AS b, r.record_ids AS records",
                g=generation,
                database_=graph.database,
            ).records
            nodes = driver.execute_query(
                "MATCH (n:OfflineEntity {generation:$g}) RETURN n.semantic_type AS type, "
                "[l IN labels(n) WHERE l <> 'OfflineEntity'][0] AS label",
                g=generation,
                database_=graph.database,
            ).records
            by_record = defaultdict(list)
            for row in rows:
                for record in row["records"] or []:
                    by_record[record].append(row)
            present = found = 0
            for q in queries:
                images = {i for t in answers[q["query_id"]]["targets"] for i in t["image_ids"]}
                facts = [f for i in images for r in image_records.get(i, ()) for f in by_record[r]]
                for a, relation, b in gold[q["intent_id"]]["triples"]:
                    found += 1
                    present += any(
                        compatible([group(f["rel"]) or f["rel"]], relation)
                        and (
                            same_endpoint(f["a"], a)
                            and same_endpoint(f["b"], b)
                            or same_endpoint(f["a"], b)
                            and same_endpoint(f["b"], a)
                        )
                        for f in facts
                    )
            labels = Counter(n["label"] for n in nodes)
            report[generation] = dict(
                nodes=len(nodes),
                facts=len(rows),
                relation_types=len({r["rel"] for r in rows}),
                unknown_share=labels.get("Unknown", 0) / len(nodes) if nodes else 0,
                default_object_share=labels.get("Object", 0) / len(nodes) if nodes else 0,
                records_with_facts=len(by_record) / total_records,
                facts_per_record=len(rows) / total_records,
                gold_triples_present=present / found if found else 0,
                gold_triples=found,
            )
    finally:
        driver.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
