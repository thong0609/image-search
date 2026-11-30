"""Build the experimental hybrid generation: rule graph + closed-schema LLM additions.

Uses OpenAI (paid) for the additions; requests are checkpointed under --output-dir so a
re-run never pays twice. Writes only its own generation id (`hybrid-v1-<hash>`).
"""

import argparse
import json
import time
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from image_search.adapters.postgres.database import create_database_engine
from image_search.adapters.qdrant.metadata import name_key
from image_search.config import get_settings
from image_search.graph.offline.experiment_store import write_generation
from image_search.graph.offline.extract import Settings
from image_search.graph.offline.hybrid import HybridExtractor, added_facts, batches
from image_search.library import Library
from image_search.planner.paper.resources import normalize
from image_search.search import SearchService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rule-artifact", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, help="Pilot: only the first N requests")
    parser.add_argument("--no-write", action="store_true", help="Call the LLM, skip Neo4j")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    db = create_database_engine(settings)
    service = SearchService(settings.storage_root / "thumbnails")
    service.library = Library(db, settings.auth_private_key)
    service.load(False)
    records = [r for rows in service.engine.catalog.records.values() for r in rows]
    service.close()
    db.dispose()

    rule = json.loads(args.rule_artifact.read_text())
    names = {n["id"]: n["name"] for n in rule["nodes"]}
    rule_facts = defaultdict(list)
    for fact in rule["facts"]:
        for record_id in fact["record_ids"]:
            rule_facts[record_id].append(
                [names[fact["source"]], fact["relation"], names[fact["target"]]]
            )
    groups = batches(records, rule_facts)
    if args.limit:
        groups = groups[: args.limit]
    started = time.perf_counter()
    extractor = HybridExtractor(Settings(max_tokens=8192), args.output_dir)
    results = extractor.run(groups, workers=args.workers)
    llm_seconds = time.perf_counter() - started
    kept, dropped = added_facts(results)
    usage = Counter()
    for result in results:
        if not result.get("cached"):
            usage.update({k: v for k, v in result.get("usage", {}).items() if isinstance(v, int)})
    summary = dict(
        requests=len(groups),
        new_calls=sum(1 for r in results if not r.get("cached") and "output" in r),
        cached=sum(1 for r in results if r.get("cached")),
        failed=[r["error"] for r in results if "error" in r],
        facts_added=len(kept),
        facts_dropped_ungrounded=len(dropped),
        usage=dict(usage),
        llm_seconds=llm_seconds,
        examples_added=[(rec["record_id"], f) for rec, f in kept[:15]],
        examples_dropped=[(rec["record_id"], f) for rec, f in dropped[:10]],
    )
    if args.no_write or args.limit:
        (args.output_dir / "pilot.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=1)
        )
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return

    nodes = {n["id"]: {**n, "record_ids": set(n["record_ids"])} for n in rule["nodes"]}
    facts = {f["id"]: {**f, "record_ids": set(f["record_ids"])} for f in rule["facts"]}
    scope_of = {r["record_id"]: r["entity_id"] for r in records}
    upgraded = 0

    def node(scope, name, node_type, record_id):
        nonlocal upgraded
        node_id = sha256(f"{scope}\0{normalize(name)}".encode()).hexdigest()
        row = nodes.setdefault(
            node_id,
            dict(id=node_id, name=name, type=node_type, scope=scope, record_ids=set(),
                 name_keys=[name_key(name)]),
        )  # fmt: skip
        if row["type"] == "Object" and node_type != "Object":
            row["type"] = node_type  # the rules' default yields to a typed answer
            upgraded += 1
        row["record_ids"].add(record_id)
        return node_id

    for record, fact in kept:
        scope = scope_of[record["record_id"]]
        source = node(scope, fact["source"], fact["source_type"], record["record_id"])
        target = node(scope, fact["target"], fact["target_type"], record["record_id"])
        if source == target:
            continue
        fact_id = sha256(f"{source}\0{fact['relation']}\0{target}".encode()).hexdigest()
        row = facts.setdefault(
            fact_id,
            dict(id=fact_id, source=source, relation=fact["relation"], target=target,
                 record_ids=set(), evidence="llm"),
        )  # fmt: skip
        row["record_ids"].add(record["record_id"])
    node_rows = [{**n, "record_ids": sorted(n["record_ids"])} for n in nodes.values()]
    fact_rows = [{**f, "record_ids": sorted(f["record_ids"])} for f in facts.values()]
    content = json.dumps(
        [sorted((n["id"], n["type"]) for n in node_rows), sorted(f["id"] for f in fact_rows)]
    )
    generation = "hybrid-v1-" + sha256(content.encode()).hexdigest()[:16]
    write_generation(generation, node_rows, fact_rows, "hybrid")
    summary.update(
        generation=generation,
        nodes=len(node_rows),
        facts=len(fact_rows),
        rule_facts=len(rule["facts"]),
        types_upgraded=upgraded,
        types=dict(Counter(n["type"] for n in node_rows).most_common()),
        relations=dict(Counter(f["relation"] for f in fact_rows).most_common()),
    )
    (args.output_dir / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(
        json.dumps(
            {k: v for k, v in summary.items() if not k.startswith("examples")}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
