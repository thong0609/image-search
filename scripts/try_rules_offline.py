"""Trial run of the rules-mode offline graph flow on CSV files (no LLM, no publish).

Mirrors the import worker per batch: extraction (run_parallel mode=rules) → build →
normalization (exact catalog matches only) → staging into a separate Neo4j generation.
Writes only a dedicated Qdrant work collection and the `import:<work>` staging generation;
the published registry is read for exact matches and never modified. Timings per stage.
"""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from image_search.adapters.neo4j.client import create_graph_driver
from image_search.adapters.qdrant.client import create_qdrant_client
from image_search.config import get_settings
from image_search.graph.offline.catalog import CanonicalCatalog
from image_search.graph.offline.extract import Settings
from image_search.graph.offline.models import digest
from image_search.graph.offline.normalize import IncrementalNormalizer
from image_search.graph.offline.parallel import prepare_files, run_parallel
from image_search.graph.offline.registry import build
from image_search.graph.offline.staging import stage_batch
from image_search.graph.settings import GraphSettings
from image_search.ingestion.normalization import LazyEncoder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, nargs="+")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    timings = {}

    started = time.perf_counter()
    groups = prepare_files(args.csv)
    timings["prepare_s"] = time.perf_counter() - started

    started = time.perf_counter()
    result = run_parallel(
        groups,
        args.output_dir / "extract",
        Settings(_env_file=None, api_key=None),  # rules mode must not need a key
        workers=args.workers,
        mode="rules",
    )
    timings["extract_s"] = time.perf_counter() - started
    responses = json.loads((args.output_dir / "extract" / "extractions.json").read_text())

    settings = get_settings()
    client = create_qdrant_client(settings, timeout=settings.qdrant_write_timeout)
    import sqlalchemy as sa

    from image_search.adapters.postgres.database import create_database_engine
    from image_search.adapters.postgres.schema import search_configs

    engine = create_database_engine(settings)
    with engine.connect() as conn:
        active = (
            conn.execute(sa.select(search_configs).where(search_configs.c.status == "active"))
            .mappings()
            .one()
        )
    engine.dispose()
    encoder = LazyEncoder(settings, active["vector_index"]["collection"], client)
    published = active["graph_config"].get("registry_collection")
    work = "graph_canonical_work_rulestest_" + digest([str(p.name) for p in args.csv])[:12]
    catalog = CanonicalCatalog(client, encoder, work, [published] if published else [])
    normalizer = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key=None),
        args.output_dir / "canonical",
        workers=args.workers,
        semantic=False,
    )
    graph = GraphSettings()
    driver = create_graph_driver(graph)
    build_s = normalize_s = stage_s = 0.0
    staged = 0
    try:
        for response in responses:
            t0 = time.perf_counter()
            artifact = build([response])
            t1 = time.perf_counter()
            normalized = normalizer.process(artifact)
            t2 = time.perf_counter()
            if normalized["entities"]:
                stage_batch(normalized, driver, graph.database, job_key=work)
                staged += 1
            t3 = time.perf_counter()
            build_s, normalize_s, stage_s = (
                build_s + t1 - t0,
                normalize_s + t2 - t1,
                stage_s + t3 - t2,
            )
        generation = "import:" + work
        counts = driver.execute_query(
            "MATCH (n:OfflineEntity {generation:$g}) WITH count(n) AS nodes "
            "OPTIONAL MATCH ()-[r {generation:$g}]->() WHERE r.predicate_id IS NOT NULL "
            "RETURN nodes, count(r) AS facts",
            g=generation,
            database_=graph.database,
        ).records[0]
    finally:
        normalizer.close()
        encoder.close()
        driver.close()
    timings.update(build_s=build_s, normalize_s=normalize_s, stage_s=stage_s)
    records = sum(len(g["records"]) for g in groups)
    triples = [t for r in responses for rec in r["output"]["records"] for t in rec["triples"]]
    types = Counter(
        kind for r in responses for record_types in r.get("types", {}).values()
        for kind in record_types.values()
    )  # fmt: skip
    report = dict(
        files=[p.name for p in args.csv],
        records=records,
        batches=len(groups),
        extraction_state=result["state"],
        records_with_triples=sum(
            1 for r in responses for rec in r["output"]["records"] if rec["triples"]
        ),
        triples=len(triples),
        relations=dict(Counter(t[1] for t in triples).most_common()),
        entity_types=dict(types.most_common()),
        normalization=normalizer.stats,
        staged_batches=staged,
        generation=generation,
        work_collection=work,
        neo4j_nodes=counts["nodes"],
        neo4j_facts=counts["facts"],
        timings_s=timings,
        llm_requests=0,
    )
    (args.output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
