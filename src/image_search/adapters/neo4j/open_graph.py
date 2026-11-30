"""Serving adapter joins open facts to the existing source-to-image mapping."""

from neo4j import Query

from image_search.adapters.neo4j.store import GraphStore
from image_search.adapters.qdrant.metadata import name_key
from image_search.adapters.qdrant.vectors import read_metadata
from image_search.graph.offline.models import digest
from image_search.graph.offline.semantic import identifier


class OpenGraphStore(GraphStore):
    open_graph_enabled = True

    def validate_open(self, client):
        metadata = read_metadata(client, self.settings.registry_collection)
        artifact = metadata["artifact"]
        if artifact["generation"] != self.settings.open_hash:
            raise ValueError("Open graph artifact hash không khớp cấu hình")
        if artifact["generation"] != digest(
            {k: v for k, v in artifact.items() if k != "generation"}
        ):
            raise ValueError("Open graph artifact bị thay đổi")
        if metadata["search_metadata_sha256"] != self.snapshot:
            raise ValueError("Open graph không cùng metadata snapshot")
        self.artifact = artifact
        self.predicates = {r["name"]: r["id"] for r in artifact["relations"]}
        self.registry = artifact["relations"]
        versions = self.driver.execute_query(
            "MATCH (g:OfflineGeneration {id:$g}) RETURN g.storage_version AS version",
            g=self.settings.open_generation,
            database_=self.settings.database,
        ).records
        self.semantic_storage = bool(versions and versions[0]["version"] == 2)
        self.graph_hash = digest([self.graph_hash, artifact["generation"]])
        rows = self.driver.execute_query(
            "MATCH (e:OfflineEntity {generation:$g}) RETURN count(e) AS n",
            g=self.settings.open_generation,
            database_=self.settings.database,
        ).records
        facts = self.driver.execute_query(
            "MATCH ()-[f {generation:$g}]->() WHERE f.predicate_id IS NOT NULL "
            "RETURN count(f) AS n",
            g=self.settings.open_generation,
            database_=self.settings.database,
        ).records
        if rows[0]["n"] != len(artifact["entities"]) or facts[0]["n"] != len(artifact["facts"]):
            raise ValueError("Open graph thiếu entity/cạnh")

        node_rows = self.driver.execute_query(
            "MATCH (e:OfflineEntity {generation:$g}) RETURN e.id AS id,e.name AS name,"
            "e.aliases AS aliases,e.record_ids AS record_ids,e.source_scopes AS scopes,"
            "e.name_keys AS name_keys",
            g=self.settings.open_generation,
            database_=self.settings.database,
        ).records
        source_scope = {r["record_id"]: r["entity_id"] for r in artifact["sources"]}
        expected_nodes = {
            r["id"]: (
                r["name"],
                sorted(r["aliases"]),
                sorted(r["record_ids"]),
                sorted({source_scope[i] for i in r["record_ids"]}),
                sorted({name_key(n) for n in [r["name"], *r["aliases"]]}),
            )
            for r in artifact["entities"]
        }
        actual_nodes = {
            r["id"]: (
                r["name"],
                sorted(r["aliases"]),
                sorted(r["record_ids"]),
                sorted(r["scopes"]),
                sorted(r["name_keys"]),
            )
            for r in node_rows
        }
        edge_rows = self.driver.execute_query(
            "MATCH (a)-[f {generation:$g}]->(b) WHERE f.predicate_id IS NOT NULL "
            "RETURN f.id AS id,"
            "a.id AS source,b.id AS target,f.predicate_id AS relation,f.record_ids AS record_ids",
            g=self.settings.open_generation,
            database_=self.settings.database,
        ).records
        expected_facts = {
            r["id"]: (r["source"], r["target"], r["relation"], sorted(r["record_ids"]))
            for r in artifact["facts"]
        }
        actual_facts = {
            r["id"]: (r["source"], r["target"], r["relation"], sorted(r["record_ids"]))
            for r in edge_rows
        }
        if expected_nodes != actual_nodes or expected_facts != actual_facts:
            raise ValueError("Nội dung open graph không khớp artifact")

    def select_pattern(self, pattern):
        params = {"generation": self.settings.open_generation}
        variables = {n.id: f"n{i}" for i, n in enumerate(pattern.nodes)}
        matches, clauses = [], []
        for i, node in enumerate(pattern.nodes):
            var = variables[node.id]
            matches.append(f"({var}:OfflineEntity {{generation:$generation}})")
            if node.name:
                params[f"name{i}"] = name_key(node.name)
                if node.match == "prefix":
                    clauses.append(
                        f"any(k IN {var}.name_keys WHERE k=$name{i} OR "
                        f"k STARTS WITH ($name{i} + ' '))"
                    )
                else:
                    clauses.append(f"$name{i} IN {var}.name_keys")
        for i, edge in enumerate(pattern.edges):
            if edge.relation not in self.predicates:
                raise ValueError("Quan hệ không thuộc registry đang phục vụ")
            params[f"predicate{i}"] = self.predicates[edge.relation]
            relation_type = (
                identifier(edge.relation)
                if getattr(self, "semantic_storage", False)
                else "OFFLINE_FACT"
            )
            matches.append(
                f"({variables[edge.source]})-[f{i}:{relation_type}]->({variables[edge.target]})"
            )
            clauses.append(f"f{i}.generation=$generation AND f{i}.predicate_id=$predicate{i}")
        query = "MATCH " + ", ".join(matches)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        # Source scopes are explicit provenance, not invented semantic edges.
        query += f" RETURN DISTINCT {variables[pattern.result_node]}.source_scopes AS scopes"
        rows = self.driver.execute_query(
            Query(query, timeout=self.settings.timeout),
            parameters_=params,
            database_=self.settings.database,
        ).records
        scopes = {scope for row in rows for scope in row["scopes"]}
        ids = sorted(self.canonical_ids(scopes))
        return {
            "status": "resolved" if ids else "no_graph_match",
            "entity_ids": ids,
            "method": "open_graph",
            "pattern": pattern.model_dump(),
        }
