from types import SimpleNamespace

import numpy as np
from qdrant_client import QdrantClient, models

from image_search.adapters.qdrant.vectors import QdrantVectors, point_id

IMAGES = {"a": {"e1"}, "b": {"e1", "e2"}, "c": {"e2"}, "d": set()}


def store():
    client = QdrantClient(":memory:")
    vectors = QdrantVectors(client, "images", "h1", 3)
    rows = np.eye(3, dtype=np.float32)[[0, 1, 2, 0]] + 0.01
    rows /= np.linalg.norm(rows, axis=1, keepdims=True)
    catalog = SimpleNamespace(image_entities=IMAGES)
    vectors.upload(list(IMAGES), rows, catalog, "m", "r")
    # A point of another index version must never be returned.
    client.upsert(
        "images",
        [
            models.PointStruct(
                id=point_id("old"),
                vector=[1.0, 0.0, 0.0],
                payload={"image_id": "old", "entity_ids": ["e1"], "index_sha256": "h0"},
            )
        ],
    )
    return vectors


def reference(vectors, eligible, entity_ids):
    """The previous implementation: scroll Qdrant with the full filter."""
    points, _ = vectors.client.scroll(
        "images",
        limit=100,
        scroll_filter=models.Filter(
            must=[
                *vectors.index_conditions(),
                *(
                    [models.HasIdCondition(has_id=[point_id(i) for i in sorted(eligible)])]
                    if eligible is not None
                    else []
                ),
                *(
                    [
                        models.FieldCondition(
                            key="entity_ids", match=models.MatchAny(any=sorted(entity_ids))
                        )
                    ]
                    if entity_ids is not None
                    else []
                ),
            ]
        ),
        with_payload=["image_id"],
    )
    return {p.payload["image_id"] for p in points}


def test_cached_filter_matches_qdrant_scroll():
    vectors = store()
    cases = [
        (None, None),
        ({"a", "b", "c", "d", "x"}, None),
        ({"a", "c"}, None),
        (None, {"e2"}),
        ({"a", "b"}, {"e2"}),
        ({"old"}, None),
    ]
    for eligible, entity_ids in cases:
        assert vectors.filtered_ids(eligible, entity_ids) == reference(
            vectors, eligible, entity_ids
        )
    assert vectors.filtered_ids(set(), None) == set()


def test_covering_eligible_set_gives_the_same_search():
    vectors = store()
    query = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    everything = vectors.search(query, 10)
    assert {r["image_id"] for r in everything} == set(IMAGES)
    assert vectors.search(query, 10, eligible={"a", "b", "c", "d", "extra"}) == everything
    narrowed = vectors.search(query, 10, eligible={"b", "c"})
    assert [r["image_id"] for r in narrowed] == [
        r["image_id"] for r in everything if r["image_id"] in "bc"
    ]
