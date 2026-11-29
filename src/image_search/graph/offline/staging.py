"""Append completed batches to one job's Neo4j staging; vectors stay in its catalog."""

from image_search.graph.offline.models import digest


def stage_batch(artifact, driver, database, job_key):
    if artifact["generation"] != digest({k: v for k, v in artifact.items() if k != "generation"}):
        raise ValueError("Artifact hash không khớp")
    generation = "import:" + job_key

    def write(tx):
        # Set union preserves evidence across batches and makes checkpoint replay idempotent.
        tx.run(
            "UNWIND $rows AS r MERGE (e:OfflineEntity {generation:$g,id:r.id}) "
            "SET e.name=r.name,e.scope=r.scope,e.kind=r.kind,"
            "e.source_entity_id=r.source_entity_id, "
            "e.aliases=reduce(xs=coalesce(e.aliases,[]), x IN r.aliases | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END), "
            "e.record_ids=reduce(xs=coalesce(e.record_ids,[]), x IN r.record_ids | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END)",
            rows=artifact["entities"],
            g=generation,
        ).consume()
        tx.run(
            "UNWIND $rows AS r MERGE (p:OfflinePredicate {generation:$g,id:r.id}) "
            "SET p.name=r.name,p.definition=r.definition,p.direction=r.direction, "
            "p.aliases=reduce(xs=coalesce(p.aliases,[]), x IN r.aliases | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END)",
            rows=artifact["relations"],
            g=generation,
        ).consume()
        tx.run(
            "UNWIND $rows AS r MATCH (a:OfflineEntity {generation:$g,id:r.source}), "
            "(b:OfflineEntity {generation:$g,id:r.target}) "
            "MERGE (a)-[f:OFFLINE_FACT {generation:$g,id:r.id}]->(b) "
            "SET f.predicate_id=r.relation, "
            "f.record_ids=reduce(xs=coalesce(f.record_ids,[]), x IN r.record_ids | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END)",
            rows=artifact["facts"],
            g=generation,
        ).consume()
        # Only validate this batch; earlier batches already exist in the same staging.
        count = tx.run(
            "MATCH ()-[f:OFFLINE_FACT {generation:$g}]->() WHERE f.id IN $ids RETURN count(f) AS n",
            g=generation,
            ids=[f["id"] for f in artifact["facts"]],
        ).single()["n"]
        if count != len(artifact["facts"]):
            raise ValueError("Graph staging thiếu fact của batch")

    driver.execute_query(
        "CREATE CONSTRAINT offline_entity_id IF NOT EXISTS FOR (e:OfflineEntity) "
        "REQUIRE (e.generation,e.id) IS UNIQUE",
        database_=database,
    )
    with driver.session(database=database) as session:
        session.execute_write(write)
