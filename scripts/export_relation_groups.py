"""Export raw predicate → relation group table for review; reads Neo4j, writes nothing to it."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from neo4j import GraphDatabase

from image_search.graph.settings import GraphSettings
from image_search.planner.paper.relations import GROUPS, group


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    settings = GraphSettings()
    driver = GraphDatabase.driver(
        settings.uri, auth=(settings.username, settings.password.get_secret_value())
    )
    try:
        rows = driver.execute_query(
            "MATCH (a:OfflineEntity {generation:$g})-[r]->(b:OfflineEntity {generation:$g}) "
            "WHERE r.predicate_id IS NOT NULL RETURN type(r) AS predicate, count(*) AS facts, "
            "collect(a.name + ' → ' + b.name)[..2] AS examples ORDER BY facts DESC",
            g=args.generation,
            database_=settings.database,
        ).records
    finally:
        driver.close()
    table = [dict(r) | {"group": group(r["predicate"])} for r in rows]
    with (args.output_dir / "relation-groups.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, ["group", "predicate", "facts", "examples"])
        writer.writeheader()
        for row in sorted(table, key=lambda r: (r["group"] or "~", -r["facts"])):
            writer.writerow(row | {"examples": " | ".join(row["examples"])})
    facts = Counter()
    for row in table:
        facts[row["group"]] += row["facts"]
    summary = {
        "generation": args.generation,
        "predicates": len(table),
        "facts": sum(facts.values()),
        "unmapped_predicates": [r["predicate"] for r in table if r["group"] is None],
        "groups": {
            name: {"literals": literals, "facts": facts[name]} for name, _, literals in GROUPS
        },
    }
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "groups"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
