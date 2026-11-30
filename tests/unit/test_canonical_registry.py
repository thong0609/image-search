"""Published aliases and prior batches are consulted before any embedding/API call."""

import json

import httpx
import numpy as np
from qdrant_client import QdrantClient

from image_search.adapters.qdrant.vectors import save_metadata
from image_search.graph.offline.catalog import CanonicalCatalog
from image_search.graph.offline.extract import Settings
from image_search.graph.offline.normalize import IncrementalNormalizer
from image_search.graph.offline.registry import build


class Encoder:
    dimensions = 2
    index = {"config": {"model": "fake", "revision": "fixed"}, "processor_sha256": "p"}

    def __init__(self):
        self.texts = []

    def encode_texts(self, texts):
        self.texts.extend(texts)
        return np.array([[1.0, 0.0]] * len(texts)), [{"truncated": False}] * len(texts)


def extracted(rid, scope, name, relation="PART_OF", target="Nơi A"):
    return build(
        [
            {
                "input": {
                    "entity_id": scope,
                    "records": [{"record_id": rid, "entity_name": target}],
                },
                "output": {"records": [{"record_id": rid, "triples": [[name, relation, target]]}]},
            }
        ]
    )


def test_alias_in_published_catalog_skips_query_embedding_and_llm(tmp_path):
    client = QdrantClient(":memory:")
    encoder = Encoder()
    old = extracted("old", "A", "Cổng A")
    source = CanonicalCatalog(client, encoder, "published")
    for kind in ("entities", "relations"):
        for row in old[kind]:
            row = {**row, "source_scopes": ["A"]}
            if row["name"] == "Cổng A":
                row["aliases"] = ["Lối vào A"]
            source.store(kind, row, source.embed(row))
    save_metadata(
        client,
        "published",
        {
            "artifact": old,
            "processor_sha256": "p",
            "dimensions": 2,
            "encoder": encoder.index["config"],
        },
    )
    # Alias is carried by the published artifact, not just its vector payload.
    old["entities"] = list(source.rows["entities"].values())
    save_metadata(
        client,
        "published",
        {
            "artifact": old,
            "processor_sha256": "p",
            "dimensions": 2,
            "encoder": encoder.index["config"],
        },
    )
    encoder.texts.clear()
    calls = []
    catalog = CanonicalCatalog(client, encoder, "job", ["published"])
    resolver = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        transport=httpx.MockTransport(lambda request: calls.append(request)),
    )
    try:
        normalized = resolver.process(extracted("new", "A", "Lối vào A"))
        assert not encoder.texts
        assert not calls
        assert len(normalized["entities"]) == 2
        assert (
            next(r for r in normalized["entities"] if r["name"] == "Cổng A")["id"]
            == next(r for r in old["entities"] if r["name"] == "Cổng A")["id"]
        )
    finally:
        resolver.close()
        client.close()


def test_miss_queries_published_top_k_in_similarity_order_then_keeps_decision_for_next_batch(
    tmp_path,
):
    client = QdrantClient(":memory:")
    encoder = Encoder()
    old = extracted("old", "A", "Cổng A")
    seed = CanonicalCatalog(client, encoder, "published")
    for kind in ("entities", "relations"):
        for row in old[kind]:
            seed.store(kind, {**row, "source_scopes": ["A"]}, seed.embed(row))
    save_metadata(
        client,
        "published",
        {
            "artifact": {**old, "entities": list(seed.rows["entities"].values())},
            "processor_sha256": "p",
            "encoder": encoder.index["config"],
            "dimensions": 2,
        },
    )
    target = next(r["id"] for r in old["entities"] if r["name"] == "Cổng A")
    calls = []

    def handler(request):
        payload = json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(payload)
        assert target in [r["id"] for r in payload["candidates"]]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps({"match_id": target, "definition": ""})},
                    }
                ]
            },
        )

    catalog = CanonicalCatalog(client, encoder, "job", ["published"])
    encoder.texts.clear()
    resolver = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        transport=httpx.MockTransport(handler),
    )
    try:
        first = resolver.process(extracted("first", "A", "Cổng chính A"))
        second = resolver.process(extracted("second", "A", "Cổng chính A"))
        assert len(calls) == 1
        assert encoder.texts == ["Cổng chính A"]
        assert first["facts"][0]["source"] == second["facts"][0]["source"] == target
        assert resolver.stats["exact_matches"] >= 1
    finally:
        resolver.close()
        client.close()


def test_same_generic_name_under_different_owner_does_not_auto_merge():
    client = QdrantClient(":memory:")
    encoder = Encoder()
    catalog = CanonicalCatalog(
        client,
        encoder,
        "job",
        seed={
            "entities": [
                {
                    "id": "old",
                    "name": "Lối vào",
                    "aliases": [],
                    "scope": "A",
                    "source_scopes": ["A"],
                }
            ]
        },
    )
    assert catalog.exact("entities", {"id": "new", "name": "Lối vào", "scope": "B"}) is None
    client.close()


def test_restart_reuses_alias_mapping_and_does_not_reembed(tmp_path):
    client = QdrantClient(":memory:")
    encoder = Encoder()
    settings = Settings(_env_file=None, api_key="test")

    def no_merge(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps({"match_id": None, "definition": ""})},
                    }
                ]
            },
        )

    first = IncrementalNormalizer(
        CanonicalCatalog(client, encoder, "job"),
        settings,
        tmp_path,
        transport=httpx.MockTransport(no_merge),
    )
    normalized = first.process(extracted("first", "A", "Cổng A"))
    first.close()
    encoder.texts.clear()
    calls = []
    restarted = IncrementalNormalizer(
        CanonicalCatalog(client, encoder, "job"),
        settings,
        tmp_path,
        transport=httpx.MockTransport(lambda request: calls.append(request)),
    )
    try:
        again = restarted.process(extracted("second", "A", "Cổng A"))
        assert again["facts"][0]["source"] == normalized["facts"][0]["source"]
        assert not encoder.texts
        assert not calls
        assert again["facts"][0]["record_ids"] == ["second"]
    finally:
        restarted.close()
        client.close()


def test_model_cannot_choose_an_id_outside_db_candidates(tmp_path):
    import pytest

    client = QdrantClient(":memory:")
    encoder = Encoder()
    catalog = CanonicalCatalog(client, encoder, "job")
    catalog.store("entities", {"id": "existing", "name": "Cổng A", "scope": "A"})
    resolver = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps({"match_id": "invented", "definition": ""})
                            },
                        }
                    ]
                },
            )
        ),
    )
    try:
        with pytest.raises(ValueError, match="ngoài top-K"):
            resolver.process(extracted("new", "A", "Cổng chính A"))
        assert "invented" not in catalog.rows["entities"]
    finally:
        resolver.close()
        client.close()


def test_stage_reuses_canonical_vectors_without_encoding_again(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from image_search.graph.offline.publish import stage

    client = QdrantClient(":memory:")
    encoder = Encoder()
    encoder.vector_store = SimpleNamespace(client=client)
    resolver = IncrementalNormalizer(
        CanonicalCatalog(client, encoder, "job"),
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps({"match_id": None, "definition": ""})
                            },
                        }
                    ]
                },
            )
        ),
    )
    normalized = resolver.process(extracted("first", "A", "Cổng A"))
    encoder.texts.clear()
    driver = Mock()
    driver.session.return_value.__enter__ = Mock(return_value=driver.session.return_value)
    driver.session.return_value.__exit__ = Mock(return_value=False)
    tx = Mock()
    tx.run.return_value.__iter__ = Mock(return_value=iter([]))
    tx.run.return_value.single.side_effect = [
        {"n": len(normalized["entities"])},
        {"n": len(normalized["facts"])},
        {"n": 0},
    ]
    driver.session.return_value.execute_write.side_effect = lambda callback: callback(tx)
    try:
        stage(normalized, encoder, driver, "neo4j")
        assert not encoder.texts
    finally:
        resolver.close()
        client.close()


def test_normalization_requests_overlap_and_commit_canonical_ids(tmp_path):
    import threading

    client = QdrantClient(":memory:")
    encoder = Encoder()
    catalog = CanonicalCatalog(client, encoder, "job")
    catalog.store("entities", {"id": "existing", "name": "Nơi khác", "scope": "Z"})
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    calls = []

    def handler(request):
        with lock:
            calls.append(request)
            number = len(calls)
        if number <= 2:
            barrier.wait(timeout=3)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps({"match_id": None, "definition": ""})},
                    }
                ]
            },
        )

    resolver = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        workers=2,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = resolver.process(extracted("record", "A", "Cổng A"))
        assert len(result["entities"]) == 2
        assert len(calls) >= 2
        assert resolver.stats["completed"] == 3
    finally:
        resolver.close()
        client.close()


def test_cached_mapping_and_alias_cannot_collapse_relation_endpoints(tmp_path):
    artifact = extracted("new", "A", "Cổng A")
    owner = next(r for r in artifact["entities"] if r["name"] == "Nơi A")
    part = next(r for r in artifact["entities"] if r["name"] == "Cổng A")
    client = QdrantClient(":memory:")
    catalog = CanonicalCatalog(client, Encoder(), "job")
    catalog.store("entities", {**owner, "aliases": ["Cổng A"], "source_scopes": ["A"]})
    for row in artifact["relations"]:
        catalog.store("relations", row)
    resolver = IncrementalNormalizer(
        catalog,
        Settings(_env_file=None, api_key="test"),
        tmp_path,
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(AssertionError("No API"))
        ),
    )
    resolver.mapping["entities"][part["id"]] = owner["id"]
    try:
        normalized = resolver.process(artifact)
        assert all(f["source"] != f["target"] for f in normalized["facts"])
        assert resolver.mapping["entities"][part["id"]] != resolver.mapping["entities"][owner["id"]]
    finally:
        resolver.close()
        client.close()
