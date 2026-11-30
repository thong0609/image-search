"""Write an experimental graph generation (nodes per scope, closed relation types).

Only nodes/relations carrying this generation id are deleted or created; other
generations, including the serving one, are untouched.
"""

from collections import defaultdict

from neo4j import GraphDatabase

from image_search.graph.offline.semantic import identifier
from image_search.graph.settings import GraphSettings


def write_generation(generation, node_rows, fact_rows, kind):
    """node_rows: id, name, type, scope, record_ids, name_keys. fact_rows: id, source,
    relation, target, record_ids. Idempotent for one generation id."""
    settings = GraphSettings()
    driver = GraphDatabase.driver(
        settings.uri, auth=(settings.username, settings.password.get_secret_value())
    )

    def write(tx):
        tx.run("MATCH (n:OfflineEntity {generation:$g}) DETACH DELETE n", g=generation).consume()
        by_type = defaultdict(list)
        for row in node_rows:
            by_type[row["type"]].append(row)
        for node_type, rows in by_type.items():
            tx.run(
                f"UNWIND $rows AS r CREATE (n:OfflineEntity:{identifier(node_type)} "
                "{generation:$g, id:r.id, name:r.name, aliases:[], name_keys:r.name_keys,"
                " scope:r.scope, source_scopes:[r.scope], record_ids:r.record_ids,"
                " semantic_type:r.type, kind:$kind})",
                rows=rows,
                g=generation,
                kind=kind,
            ).consume()
        by_relation = defaultdict(list)
        for row in fact_rows:
            by_relation[row["relation"]].append(row)
        for relation, rows in by_relation.items():
            tx.run(
                "UNWIND $rows AS r MATCH (a:OfflineEntity {generation:$g, id:r.source}),"
                "(b:OfflineEntity {generation:$g, id:r.target}) "
                f"CREATE (a)-[:{identifier(relation)} {{generation:$g, id:r.id,"
                " predicate_id:$p, record_ids:r.record_ids}]->(b)",
                rows=rows,
                g=generation,
                p=relation,
            ).consume()

    try:
        with driver.session(database=settings.database) as session:
            session.execute_write(write)
    finally:
        driver.close()
