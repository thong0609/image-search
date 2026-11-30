"""Published catalog plus a job-private canonical overlay, persisted in Qdrant."""

from uuid import NAMESPACE_URL, uuid5

from qdrant_client import models

from image_search.adapters.qdrant.vectors import read_metadata, save_metadata
from image_search.graph.offline.models import digest, name_key


def vector_text(row):
    return row["name"] + (". " + row["definition"] if row.get("definition") else "")


class CanonicalCatalog:
    def __init__(self, client, encoder, collection, published_collections=(), seed=None):
        self.client, self.encoder, self.collection = client, encoder, collection
        self.published_collections = list(published_collections)
        self.rows = {"entities": {}, "relations": {}}
        self.aliases = {"entities": {}, "relations": {}}
        self.locations = {}
        self.source_ids = {}
        self.embedded = 0
        self.exact_matches = 0
        # None: write each store immediately. A dict: buffer stores until flush().
        self.buffer = None
        for source in self.published_collections:
            metadata = read_metadata(client, source)
            if (
                metadata.get("processor_sha256") != encoder.index["processor_sha256"]
                or metadata.get("dimensions") != encoder.dimensions
                or metadata.get("encoder", {}).get("model") != encoder.index["config"].get("model")
                or metadata.get("encoder", {}).get("revision")
                != encoder.index["config"].get("revision")
            ):
                raise ValueError("Published registry không cùng encoder; cần migration vector")
            for kind in self.rows:
                for row in metadata["artifact"][kind]:
                    self.register(kind, row, source)
        if seed:
            for kind in self.rows:
                for row in seed.get(kind, []):
                    self.register(kind, row, None)
        if client.collection_exists(collection):
            metadata = read_metadata(client, collection)
            if (
                metadata.get("processor_sha256") != encoder.index["processor_sha256"]
                or metadata.get("dimensions") != encoder.dimensions
                or metadata.get("encoder", {}).get("model") != encoder.index["config"].get("model")
                or metadata.get("encoder", {}).get("revision")
                != encoder.index["config"].get("revision")
            ):
                raise ValueError("Checkpoint registry không cùng encoder; cần migration vector")
            points, offset = [], None
            while True:
                page, offset = client.scroll(
                    collection, limit=256, offset=offset, with_payload=True, with_vectors=False
                )
                points.extend(page)
                if offset is None:
                    break
            for point in points:
                self.register(point.payload["registry_kind"], point.payload, collection)

    def register(self, kind, row, collection):
        old = self.rows[kind].get(row["id"])
        merged = {**row}
        if old:
            merged["aliases"] = sorted(
                set(old.get("aliases", []) + row.get("aliases", []) + [old["name"]])
            )
            merged["record_ids"] = sorted(
                set(old.get("record_ids", []) + row.get("record_ids", []))
            )
            merged["source_scopes"] = sorted(
                set(old.get("source_scopes", []) + row.get("source_scopes", []))
            )
        self.rows[kind][row["id"]] = merged
        if kind == "entities":
            for source_id in merged.get("source_ids", []) + (
                [merged["source_entity_id"]] if merged.get("source_entity_id") else []
            ):
                self.source_ids.setdefault(source_id, set()).add(row["id"])
        for name in [merged["name"], *merged.get("aliases", [])]:
            self.aliases[kind].setdefault(name_key(name), set()).add(row["id"])
        if collection:
            self.locations[(kind, row["id"])] = collection
        return merged

    def exact(self, kind, row):
        if row["id"] in self.rows[kind]:
            self.exact_matches += 1
            return self.rows[kind][row["id"]]
        if kind == "entities" and row.get("source_entity_id"):
            source_matches = self.source_ids.get(row["source_entity_id"], set())
            if len(source_matches) == 1:
                self.exact_matches += 1
                return self.rows[kind][next(iter(source_matches))]
        ids = self.aliases[kind].get(name_key(row["name"]), set())
        candidates = [self.rows[kind][i] for i in ids]
        if kind == "entities":
            # Common names in different owner scopes must not auto-merge.
            scope = row.get("scope")
            candidates = [
                r
                for r in candidates
                if scope in r.get("source_scopes", [r.get("scope")])
                or (
                    row.get("source_entity_id")
                    and row["source_entity_id"] in r.get("source_ids", [r.get("source_entity_id")])
                )
            ]
        if len(candidates) == 1:
            self.exact_matches += 1
            return candidates[0]
        return None

    def ensure(self):
        # Checked once per catalog: asking Qdrant before every store was ~10% of runtime.
        if getattr(self, "_ensured", False):
            return
        self._ensured = True
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(
                    size=self.encoder.dimensions, distance=models.Distance.COSINE
                ),
            )
            save_metadata(
                self.client,
                self.collection,
                {
                    "encoder": self.encoder.index["config"],
                    "processor_sha256": self.encoder.index["processor_sha256"],
                    "dimensions": self.encoder.dimensions,
                },
            )

    def flush(self):
        """Write buffered stores: one upsert for new vectors, one batch for payloads."""
        if not self.buffer:
            return
        points = [
            models.PointStruct(id=point, vector=entry["vector"], payload=entry["payload"])
            for point, entry in self.buffer.items()
            if entry["vector"] is not None
        ]
        payloads = [
            models.SetPayloadOperation(
                set_payload=models.SetPayload(payload=entry["payload"], points=[point])
            )
            for point, entry in self.buffer.items()
            if entry["vector"] is None
        ]
        if points:
            self.client.upsert(self.collection, points, wait=True)
        if payloads:
            self.client.batch_update_points(self.collection, payloads, wait=True)
        self.buffer = {}

    def embed(self, row):
        vectors, details = self.encoder.encode_texts([vector_text(row)])
        if details[0]["truncated"]:
            raise ValueError("Canonical name/definition bị cắt token")
        self.embedded += 1
        return vectors[0]

    def embed_many(self, rows):
        """One encoder call for several rows (same vectors as embed, much faster)."""
        if not rows:
            return []
        vectors, details = self.encoder.encode_texts([vector_text(r) for r in rows])
        if any(d["truncated"] for d in details):
            raise ValueError("Canonical name/definition bị cắt token")
        self.embedded += len(rows)
        return list(vectors)

    def vector(self, kind, row):
        source = self.locations.get((kind, row["id"]))
        if source:
            points = self.client.retrieve(
                source, [str(uuid5(NAMESPACE_URL, row["id"]))], with_vectors=True
            )
            if points and vector_text(points[0].payload) == vector_text(row):
                return points[0].vector
        return self.embed(row)

    def candidates(self, kind, row, vector, top_k=5, exclude=()):
        # Legacy graph nodes without vectors are bootstrapped locally, once, without an LLM.
        for candidate in list(self.rows[kind].values()):
            if (kind, candidate["id"]) not in self.locations:
                self.store(kind, candidate, self.embed(candidate))
        best = {}
        for source in dict.fromkeys([*self.published_collections, self.collection]):
            if not self.client.collection_exists(source):
                continue
            hits = self.client.query_points(
                source,
                query=vector.tolist(),
                limit=top_k + len(exclude),
                query_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="registry_kind", match=models.MatchValue(value=kind)
                        )
                    ]
                ),
                with_payload=True,
                with_vectors=False,
            ).points
            for hit in hits:
                cid = hit.payload["id"]
                if cid in exclude or cid == row["id"]:
                    continue
                if cid not in best or hit.score > best[cid][0]:
                    best[cid] = (hit.score, self.rows[kind][cid])
        return [
            r for _, r in sorted(best.values(), key=lambda item: (-item[0], item[1]["id"]))[:top_k]
        ]

    def store(self, kind, row, vector=None):
        merged = self.register(kind, row, None)
        source = self.locations.get((kind, row["id"]))
        self.ensure()
        payload = {**merged, "registry_kind": kind}
        if self.buffer is not None:
            # Last write per point wins; a later payload-only store keeps the vector.
            point = str(uuid5(NAMESPACE_URL, row["id"]))
            entry = self.buffer.setdefault(point, {"vector": None})
            entry["payload"] = payload
            if vector is not None:
                entry["vector"] = list(vector)
            elif entry["vector"] is None and source != self.collection:
                entry["vector"] = list(self.vector(kind, merged))
            self.locations[(kind, row["id"])] = self.collection
            return merged
        if vector is None and source == self.collection:
            self.client.set_payload(
                self.collection, payload, [str(uuid5(NAMESPACE_URL, row["id"]))], wait=True
            )
        else:
            if vector is None:
                vector = self.vector(kind, merged)
            self.client.upsert(
                self.collection,
                [
                    models.PointStruct(
                        id=str(uuid5(NAMESPACE_URL, row["id"])),
                        vector=list(vector),
                        payload=payload,
                    )
                ],
                wait=True,
            )
        self.locations[(kind, row["id"])] = self.collection
        return merged

    @property
    def vector_sources(self):
        return [self.collection, *self.published_collections]


def remap(artifact, mapping, catalog):
    entities, relations, facts = {}, {}, {}
    for kind, output in [("entities", entities), ("relations", relations)]:
        for row in artifact[kind]:
            key = mapping[kind][row["id"]]
            canonical = catalog.rows[kind][key]
            target = output.setdefault(key, {**canonical, "record_ids": []})
            target["record_ids"] = sorted(
                set(target["record_ids"]) | set(row.get("record_ids", []))
            )
    for fact in artifact["facts"]:
        a = mapping["entities"][fact["source"]]
        b = mapping["entities"][fact["target"]]
        relation = mapping["relations"][fact["relation"]]
        if a == b:
            raise ValueError("Canonical merge tạo self-loop")
        key = digest((a, relation, b))
        row = facts.setdefault(
            key,
            {**fact, "id": key, "source": a, "target": b, "relation": relation, "record_ids": []},
        )
        row["record_ids"] = sorted(set(row["record_ids"]) | set(fact["record_ids"]))
    result = {
        "entities": sorted(entities.values(), key=lambda r: r["id"]),
        "relations": sorted(relations.values(), key=lambda r: r["id"]),
        "facts": sorted(facts.values(), key=lambda r: r["id"]),
        "sources": artifact["sources"],
        "extraction_sha256": artifact["extraction_sha256"],
        "decisions": mapping,
        "registry_sources": catalog.vector_sources,
    }
    return {**result, "generation": digest(result)}
