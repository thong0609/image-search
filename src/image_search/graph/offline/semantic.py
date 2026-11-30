"""Materialize semantic labels and relationship types without changing registry IDs."""

import re
from collections import defaultdict


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value):
        raise ValueError(f"Invalid semantic identifier: {value!r}")
    if value in {"OfflineEntity", "OfflinePredicate", "OfflineGeneration", "OFFLINE_FACT"}:
        raise ValueError("Semantic identifier conflicts with storage schema")
    return "`" + value + "`"


def materialize(tx, generation):
    """Atomic, repeatable migration; callers run this within their write transaction.

    Keep OfflineEntity as a technical identity label, alongside its semantic label.
    Unknown types stay explicitly Unknown; never infer a type from graph connectivity.
    """
    nodes = list(
        tx.run(
            "MATCH (n:OfflineEntity {generation:$g}) "
            'RETURN n.id AS id,coalesce(n.semantic_type,"Unknown") AS kind',
            g=generation,
        )
    )
    groups = defaultdict(list)
    for row in nodes:
        identifier(row["kind"])
        groups[row["kind"]].append(row["id"])
    predicates = list(
        tx.run(
            "MATCH (p:OfflinePredicate {generation:$g}) RETURN p.id AS id,p.name AS name",
            g=generation,
        )
    )
    for row in predicates:
        identifier(row["name"])
    legacy = tx.run(
        "MATCH ()-[r:OFFLINE_FACT {generation:$g}]->() "
        "WHERE NOT r.predicate_id IN $ids RETURN count(r) AS n",
        g=generation,
        ids=[r["id"] for r in predicates],
    ).single()["n"]
    if legacy:
        raise ValueError("Unregistered predicates: migration refused")
    for label, ids in groups.items():
        tx.run(
            "MATCH (n:OfflineEntity {generation:$g}) WHERE n.id IN $ids "
            f"SET n:{identifier(label)},n.semantic_type=$label",
            g=generation,
            ids=ids,
            label=label,
        ).consume()
    converted = 0
    for predicate in predicates:
        relation = identifier(predicate["name"])
        result = tx.run(
            "MATCH (a:OfflineEntity {generation:$g})-[old:OFFLINE_FACT {generation:$g}]->"
            "(b:OfflineEntity {generation:$g}) WHERE old.predicate_id=$pid "
            f"MERGE (a)-[new:{relation} {{generation:$g,id:old.id}}]->(b) "
            "WITH old,new,reduce(xs=coalesce(new.record_ids,[]), "
            "x IN coalesce(old.record_ids,[]) | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END) AS evidence "
            "SET new=properties(old),new.record_ids=evidence DELETE old RETURN count(new) AS n",
            g=generation,
            pid=predicate["id"],
        ).single()
        converted += result["n"]
    tx.run("MERGE (g:OfflineGeneration {id:$g}) SET g.storage_version=2", g=generation).consume()
    return {
        "nodes": len(nodes),
        "converted_facts": converted,
        "types": dict((k, len(v)) for k, v in groups.items()),
    }


def write_facts(tx, artifact, generation):
    """Write a completed batch directly with semantic relationship types."""
    relations = {r["id"]: r["name"] for r in artifact["relations"]}
    groups = defaultdict(list)
    for fact in artifact["facts"]:
        name = relations[fact["relation"]]
        identifier(name)
        groups[name].append(fact)
    for name, rows in groups.items():
        tx.run(
            "UNWIND $rows AS r MATCH (a:OfflineEntity {generation:$g,id:r.source}), "
            "(b:OfflineEntity {generation:$g,id:r.target}) "
            f"MERGE (a)-[f:{identifier(name)} {{generation:$g,id:r.id}}]->(b) "
            "SET f.predicate_id=r.relation, "
            "f.record_ids=reduce(xs=coalesce(f.record_ids,[]), x IN r.record_ids | "
            "CASE WHEN x IN xs THEN xs ELSE xs+[x] END)",
            rows=rows,
            g=generation,
        ).consume()
    # Label only nodes in the current batch, not the complete import on every batch.
    groups = defaultdict(list)
    nodes = tx.run(
        "MATCH (n:OfflineEntity {generation:$g}) WHERE n.id IN $ids "
        'RETURN n.id AS id,coalesce(n.semantic_type,"Unknown") AS kind',
        g=generation,
        ids=[r["id"] for r in artifact["entities"]],
    )
    for row in nodes:
        identifier(row["kind"])
        groups[row["kind"]].append(row["id"])
    for kind, ids in groups.items():
        tx.run(
            "MATCH (n:OfflineEntity {generation:$g}) WHERE n.id IN $ids "
            f"SET n:{identifier(kind)},n.semantic_type=$kind",
            g=generation,
            ids=ids,
            kind=kind,
        ).consume()
    tx.run("MERGE (g:OfflineGeneration {id:$g}) SET g.storage_version=2", g=generation).consume()
