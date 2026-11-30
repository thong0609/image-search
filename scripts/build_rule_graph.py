"""Build an experimental rule-based graph generation from approved captions (no LLM).

Writes only nodes/relations of its own generation id (`rule-v1-<content hash>`); the
serving generation, Qdrant and ingestion are untouched. See
docs/plans/rule-based-graph-extraction.md.
"""

import argparse
import json
import time
from collections import Counter
from hashlib import sha256
from pathlib import Path

from image_search.adapters.postgres.database import create_database_engine
from image_search.adapters.qdrant.metadata import name_key
from image_search.config import get_settings
from image_search.graph.offline.experiment_store import write_generation
from image_search.graph.offline.rules import extract, tidy
from image_search.library import Library
from image_search.search import SearchService


def parse(nlp, text):
    words, offset = [], 0
    for sentence in nlp(tidy(text)).sentences:
        for w in sentence.words:
            words.append(
                dict(
                    id=offset + w.id,
                    text=w.text,
                    head=offset + w.head if w.head else 0,
                    deprel=w.deprel,
                    upos=w.upos,
                )
            )
        offset += len(sentence.words)
    return words


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--stanza-dir", default="var/models/stanza")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    import stanza

    nlp = stanza.Pipeline(
        "vi",
        dir=args.stanza_dir,
        package="default_fast",
        processors="tokenize,pos,lemma,depparse",
        lemma_use_identity=True,
        use_gpu=False,
        download_method=None,
        verbose=False,
    )
    settings = get_settings()
    db = create_database_engine(settings)
    service = SearchService(settings.storage_root / "thumbnails")
    service.library = Library(db, settings.auth_private_key)
    service.load(False)
    records = sorted(
        (r for rows in service.engine.catalog.records.values() for r in rows),
        key=lambda r: r["record_id"],
    )
    service.close()
    db.dispose()

    started = time.perf_counter()
    nodes, facts = {}, {}
    for record in records:
        scope = record["entity_id"]
        extraction = extract(parse(nlp, record.get("mo_ta") or ""))
        ids = {}
        for key, (name, kind) in extraction.entities.items():
            node_id = sha256(f"{scope}\0{key}".encode()).hexdigest()
            ids[key] = node_id
            node = nodes.setdefault(
                node_id,
                dict(id=node_id, name=name, type=kind, scope=scope, record_ids=set()),
            )
            node["record_ids"].add(record["record_id"])
        for fact in extraction.facts:
            fact_id = sha256(f"{ids[fact.source]}\0{fact.relation}\0{ids[fact.target]}".encode())
            row = facts.setdefault(
                fact_id.hexdigest(),
                dict(
                    id=fact_id.hexdigest(),
                    source=ids[fact.source],
                    relation=fact.relation,
                    target=ids[fact.target],
                    record_ids=set(),
                    evidence=fact.evidence,
                ),
            )
            row["record_ids"].add(record["record_id"])
    parse_seconds = time.perf_counter() - started
    content = json.dumps(
        [
            sorted((n["id"], n["type"]) for n in nodes.values()),
            sorted((f["id"], f["relation"]) for f in facts.values()),
        ],
        sort_keys=True,
    )
    generation = "rule-v1-" + sha256(content.encode()).hexdigest()[:16]

    node_rows = [
        dict(
            id=n["id"],
            name=n["name"],
            type=n["type"],
            scope=n["scope"],
            record_ids=sorted(n["record_ids"]),
            name_keys=[name_key(n["name"])],
        )
        for n in nodes.values()
    ]
    fact_rows = [{**f, "record_ids": sorted(f["record_ids"])} for f in facts.values()]
    write_generation(generation, node_rows, fact_rows, "rule")
    types = Counter(n["type"] for n in node_rows)
    stats = dict(
        generation=generation,
        records=len(records),
        nodes=len(node_rows),
        facts=len(fact_rows),
        relation_types=len({f["relation"] for f in fact_rows}),
        relations=dict(Counter(f["relation"] for f in fact_rows).most_common()),
        types=dict(types.most_common()),
        records_with_facts=len({r for f in fact_rows for r in f["record_ids"]}),
        parse_seconds=parse_seconds,
        llm_calls=0,
    )
    (args.output_dir / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2))
    (args.output_dir / "artifact.json").write_text(
        json.dumps(
            dict(generation=generation, nodes=node_rows, facts=fact_rows), ensure_ascii=False
        )
    )
    print(json.dumps({k: v for k, v in stats.items() if k != "relations"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
