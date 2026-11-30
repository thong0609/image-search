"""Back up and atomically migrate existing generations to semantic graph storage."""

import argparse
import json
from pathlib import Path

from image_search.adapters.neo4j.client import create_graph_driver
from image_search.graph.offline.semantic import materialize
from image_search.graph.settings import GraphSettings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    settings = GraphSettings()
    with create_graph_driver(settings) as driver:

        def migrate(tx):
            nodes = [
                dict(r)
                for r in tx.run(
                    "MATCH (n:OfflineEntity) RETURN properties(n) AS properties,labels(n) AS labels"
                )
            ]
            edges = [
                dict(r)
                for r in tx.run(
                    "MATCH (a:OfflineEntity)-[r]->(b:OfflineEntity) "
                    "WHERE r.predicate_id IS NOT NULL RETURN a.id AS source,b.id AS target,"
                    "type(r) AS type,properties(r) AS properties"
                )
            ]
            predicates = [
                dict(r)
                for r in tx.run("MATCH (p:OfflinePredicate) RETURN properties(p) AS properties")
            ]
            # A retry must not overwrite the original backup.
            backup = args.output_dir / "before.json"
            if not backup.exists():
                backup.write_text(
                    json.dumps(
                        dict(nodes=nodes, edges=edges, predicates=predicates),
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            generations = sorted({n["properties"]["generation"] for n in nodes})
            results = {g: materialize(tx, g) for g in generations}
            after = [
                dict(r)
                for r in tx.run(
                    "MATCH (a:OfflineEntity)-[r]->(b:OfflineEntity) "
                    "WHERE r.predicate_id IS NOT NULL RETURN a.id AS source,b.id AS target,"
                    "type(r) AS type,properties(r) AS properties"
                )
            ]

            def facts(rows):
                return sorted(
                    (r["source"], r["target"], json.dumps(r["properties"], sort_keys=True))
                    for r in rows
                )

            if facts(edges) != facts(after):
                raise ValueError("Migration changed fact identity/provenance; rolling back")
            return results

        with driver.session(database=settings.database) as session:
            results = session.execute_write(migrate)
        (args.output_dir / "report.json").write_text(json.dumps(results, indent=2))
        print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
