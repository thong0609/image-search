"""Isolated Neo4j generation; fake encoder and in-memory Qdrant, no paid API."""

import os
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
from qdrant_client import QdrantClient

from image_search.adapters.neo4j.client import create_graph_driver
from image_search.adapters.neo4j.open_graph import OpenGraphStore
from image_search.adapters.neo4j.store import GraphStore
from image_search.adapters.qdrant.vectors import read_metadata, save_metadata
from image_search.graph.offline.publish import stage
from image_search.graph.offline.registry import build
from image_search.graph.pattern import GraphPattern
from image_search.graph.settings import GraphSettings
from image_search.ingestion.publish import Publisher

pytestmark = pytest.mark.skipif(os.getenv("RUN_GRAPH_INTEGRATION") != "1", reason="Requires Neo4j")


def test_open_graph_resolves_red_facade_to_owner_before_single_image_search():
    dataset = "test-open-" + uuid4().hex
    records = [
        {
            "record_id": place,
            "image_id": place,
            "entity_id": place,
            "entity_name": "Nơi " + place,
            "leaf_label": "Công trình",
        }
        for place in ("A", "B", "C")
    ]
    responses = [
        {
            "input": {"entity_id": r["entity_id"], "records": [r]},
            "output": {
                "records": [
                    {
                        "record_id": r["record_id"],
                        "triples": [
                            [
                                ("Mái " if r["entity_id"] == "C" else "Mặt tiền ") + r["entity_id"],
                                "PART_OF",
                                r["entity_name"],
                            ],
                            [
                                ("Mái " if r["entity_id"] == "C" else "Mặt tiền ") + r["entity_id"],
                                "HAS_COLOR",
                                "Xanh" if r["entity_id"] == "B" else "Đỏ",
                            ],
                        ],
                    }
                ]
            },
        }
        for r in records
    ]
    artifact = build(responses)
    index = {"image_ids": ["A", "B", "C"], "search_metadata_sha256": "test-snapshot"}
    payloads = {r["image_id"]: {"records": [r]} for r in records}
    legacy = Publisher.extend_graph(
        {"entities": [], "image_links": [], "relations": []}, index, records
    )
    settings = GraphSettings(
        dataset_id=dataset, open_generation=artifact["generation"], open_hash=artifact["generation"]
    )
    client = QdrantClient(":memory:")
    encoder = SimpleNamespace(
        vector_store=SimpleNamespace(client=client),
        dimensions=2,
        index={"config": {"model": "fake"}, "processor_sha256": "fake"},
        encode_texts=lambda texts: (
            np.array([[1.0, 0.0]] * len(texts)),
            [{"truncated": False}] * len(texts),
        ),
    )
    with create_graph_driver(settings) as driver:
        try:
            GraphStore(driver, settings, "test-snapshot").import_graph(legacy, index, payloads)
            registry = stage(artifact, encoder, driver, settings.database)["registry_collection"]
            meta = read_metadata(client, registry)
            save_metadata(client, registry, {**meta, "search_metadata_sha256": "test-snapshot"})
            settings = settings.model_copy(update={"registry_collection": registry})
            graph = OpenGraphStore(driver, settings, "test-snapshot")
            graph.validate(index, payloads)
            graph.validate_open(client)
            pattern = GraphPattern.model_validate(
                {
                    "nodes": [
                        {"id": "n0", "name": None},
                        {"id": "n1", "name": "Mặt tiền", "match": "prefix"},
                        {"id": "n2", "name": "Đỏ"},
                    ],
                    "edges": [
                        {"source": "n1", "relation": "PART_OF", "target": "n0"},
                        {"source": "n1", "relation": "HAS_COLOR", "target": "n2"},
                    ],
                    "result_node": "n0",
                }
            )
            selected = graph.select_pattern(pattern)
            assert graph.source_ids(selected["entity_ids"]) == {"A"}
            assert graph.images_for({"A"}) == {"A"}
            from unittest.mock import Mock

            from image_search.adapters.qdrant.vectors import QdrantVectors
            from image_search.planner.schemas import QueryPlan, Step
            from image_search.retrieval.catalog import Catalog
            from image_search.retrieval.engine import RetrievalEngine
            from image_search.retrieval.keyword import build_documents, prepare_bm25
            from image_search.retrieval.listing import search_list
            from image_search.retrieval.settings import RetrievalSettings

            searchable = [
                {**r, "download_status": "success", "mo_ta": "bên trong"} for r in records
            ]
            catalog = Catalog(searchable, index["image_ids"])
            image_store = QdrantVectors(client, "test-images", "test-index", 2)
            image_store.upload(
                index["image_ids"], np.array([[1.0, 0.0]] * 3), catalog, "fake", "fake"
            )
            image_store.search = Mock(wraps=image_store.search)
            engine = RetrievalEngine(
                index["image_ids"],
                image_store,
                prepare_bm25(build_documents(searchable, index["image_ids"]), 1.2, 0.75),
                catalog,
                RetrievalSettings(_env_file=None),
                graph,
            )
            plan = QueryPlan(
                query_type="multi-hop",
                needs_clarification=False,
                clarification_question=None,
                steps=[
                    Step(
                        id="s1",
                        target_id="t1",
                        action="retrieve_images",
                        search_text="bên trong",
                        entity_mention=None,
                        conditions=[],
                        count=None,
                        depends_on=[],
                        graph_pattern=pattern,
                    )
                ],
            )
            result = search_list(engine, encoder, "bên trong nơi mặt tiền đỏ", plan, "hybrid")
            assert [r["image_id"] for r in result["groups"][0]["results"]] == ["A"]
            assert image_store.search.call_count == 1
            assert result["groups"][0]["verification_status"] == "trusted_metadata_scope"
            unknown = pattern.model_copy(deep=True)
            unknown.nodes[-1].name = "Tím"
            assert graph.select_pattern(unknown)["entity_ids"] == []
            unknown.edges[0].relation = "INVENTED"
            with pytest.raises(ValueError):
                graph.select_pattern(unknown)
        finally:
            driver.execute_query(
                "MATCH (n {dataset_id:$d}) DETACH DELETE n", d=dataset, database_=settings.database
            )
            driver.execute_query(
                "MATCH (n) WHERE n.generation=$g OR (n:OfflineGeneration AND n.id=$g) "
                "DETACH DELETE n",
                g=artifact["generation"],
                database_=settings.database,
            )
            client.close()


def test_batches_share_registry_and_graph_staging_on_replay(tmp_path):
    from unittest.mock import Mock

    from image_search.graph.offline.catalog import CanonicalCatalog
    from image_search.graph.offline.staging import stage_batch
    from image_search.ingestion.normalization import NormalizationSession

    settings = GraphSettings()
    key = "test-shared-" + uuid4().hex
    client = QdrantClient(":memory:")
    encoder = SimpleNamespace(
        dimensions=2,
        index={"config": {"model": "fake", "revision": "fixed"}, "processor_sha256": "p"},
    )
    catalog = CanonicalCatalog(client, encoder, key)
    session = NormalizationSession.__new__(NormalizationSession)
    session.catalog = catalog
    session.folder = tmp_path
    session.offline = SimpleNamespace(check=lambda: None, progress=Mock())
    session.graph_settings = settings
    session.resolver = SimpleNamespace(stats={})
    artifacts = []
    with create_graph_driver(settings) as driver:
        session.driver = driver
        try:
            for number in range(4):
                response = {
                    "input": {
                        "entity_id": "A",
                        "records": [{"record_id": str(number), "entity_name": "Nơi A"}],
                    },
                    "output": {
                        "records": [
                            {"record_id": str(number), "triples": [["Cổng A", "PART_OF", "Nơi A"]]}
                        ]
                    },
                }

                def normalize(raw):
                    for kind in ("entities", "relations"):
                        for row in raw[kind]:
                            catalog.store(kind, row, [1.0, 0.0])
                    return raw

                session.resolver.process = normalize
                session.process(response)
                artifacts.append(build([response]))
                assert len(client.get_collections().collections) == 2  # one catalog + its metadata
                assert client.count(key).count == 3
            # Restart/replay uses exactly the same job key, with no duplicated facts or provenance.
            stage_batch(artifacts[0], driver, settings.database, key)
            rows, _, _ = driver.execute_query(
                "MATCH ()-[f:OFFLINE_FACT {generation:$g}]->() RETURN f.record_ids AS refs",
                g="import:" + key,
                database_=settings.database,
            )
            assert len(rows) == 1
            assert set(rows[0]["refs"]) == {"0", "1", "2", "3"}
            rows, _, _ = driver.execute_query(
                "MATCH (e:OfflineEntity {generation:$g}) RETURN count(e) AS n",
                g="import:" + key,
                database_=settings.database,
            )
            assert rows[0]["n"] == 2
        finally:
            driver.execute_query(
                "MATCH (n {generation:$g}) DETACH DELETE n",
                g="import:" + key,
                database_=settings.database,
            )
            client.close()
