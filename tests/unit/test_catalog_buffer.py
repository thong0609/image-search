"""Buffered registry writes (rules-mode normalization) equal immediate writes."""

from unittest.mock import patch

import numpy as np
from qdrant_client import QdrantClient

from image_search.graph.offline.catalog import CanonicalCatalog


class Encoder:
    index = {"processor_sha256": "p", "config": {"model": "m", "revision": "r"}}
    dimensions = 3

    def encode_texts(self, texts):
        vectors = np.array([[1.0, float(len(t)), 0.0] for t in texts], dtype=np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors, [{"truncated": False} for _ in texts]


ROWS = [
    {"id": "e1", "name": "cổng", "scope": "s1", "record_ids": ["r1"]},
    {"id": "e2", "name": "chợ", "scope": "s1", "record_ids": ["r1"]},
]


def write(catalog):
    for row in ROWS:
        catalog.store("entities", dict(row), catalog.embed(row))
    # A later commit merges more evidence into an existing row (payload only).
    catalog.store("entities", {**ROWS[0], "record_ids": ["r2"], "aliases": ["cổng chính"]})


def snapshot(client, collection):
    points, _ = client.scroll(collection, limit=10, with_payload=True, with_vectors=True)
    return sorted(
        (p.payload["name"], sorted(p.payload["record_ids"]), tuple(np.round(p.vector, 5)))
        for p in points
    )


def test_buffered_writes_match_immediate_writes_with_two_calls():
    immediate_client, buffered_client = QdrantClient(":memory:"), QdrantClient(":memory:")
    write(CanonicalCatalog(immediate_client, Encoder(), "registry"))

    catalog = CanonicalCatalog(buffered_client, Encoder(), "registry")
    catalog.buffer = {}
    with (
        patch.object(buffered_client, "upsert", wraps=buffered_client.upsert) as upsert,
        patch.object(
            buffered_client, "set_payload", wraps=buffered_client.set_payload
        ) as set_payload,
    ):
        write(catalog)
        assert buffered_client.count("registry").count == 0  # nothing written before flush
        catalog.flush()
    registry_upserts = [c for c in upsert.call_args_list if c.args[0] == "registry"]
    assert len(registry_upserts) == 1 and set_payload.call_count == 0
    assert snapshot(buffered_client, "registry") == snapshot(immediate_client, "registry")
    by_name = {name: records for name, records, _ in snapshot(buffered_client, "registry")}
    assert by_name["cổng"] == ["r1", "r2"]  # the later commit merged into the same point


def test_flushed_registry_reloads_like_an_immediate_one():
    client = QdrantClient(":memory:")
    catalog = CanonicalCatalog(client, Encoder(), "registry")
    catalog.buffer = {}
    write(catalog)
    catalog.flush()
    # A payload-only update of a point already in the collection is batched too.
    catalog.store("entities", {**ROWS[1], "record_ids": ["r3"]})
    catalog.flush()
    reloaded = CanonicalCatalog(client, Encoder(), "registry")
    assert set(reloaded.rows["entities"]) == {"e1", "e2"}
    assert sorted(reloaded.rows["entities"]["e2"]["record_ids"]) == ["r1", "r3"]
