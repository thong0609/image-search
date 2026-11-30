from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from image_search.planner.paper.resources import Resources
from image_search.planner.paper.service import PaperFallback, boost, combine
from image_search.search import SearchService


def test_in_memory_schema_paths_are_all_shortest_in_both_directions():
    resources = Resources(None, None, "g")
    resources.use(
        {
            "signatures": [
                ("Course", "TAUGHT_AT", "Room"),
                ("Room", "LOCATED_AT", "Floor"),
                ("Course", "HELD_ON", "Floor"),
                ("Place", "NEXT_TO", "Place"),
            ]
        }
    )
    assert resources.paths("Course", "Floor") == [[["Course", "HELD_ON", "Floor", False]]]
    assert resources.paths("Floor", "Room") == [[["Room", "LOCATED_AT", "Floor", True]]]
    two_hop = Resources(None, None, "g")
    two_hop.use({"signatures": [("Course", "TAUGHT_AT", "Room"), ("Room", "LOCATED_AT", "Floor")]})
    assert two_hop.paths("Course", "Floor") == [
        [["Course", "TAUGHT_AT", "Room", False], ["Room", "LOCATED_AT", "Floor", False]]
    ]
    assert resources.paths("Place", "Place") == [[], [["Place", "NEXT_TO", "Place", False]]]
    assert resources.paths("Course", "Unknown") == []


def test_scope_tiers_prefer_graph_and_place_agreement():
    places = [{"scopes": ["s1", "s2"]}]
    assert combine({"s2", "s9"}, places) == ([{"s2"}, {"s1", "s2"}], {"s1", "s2"})
    assert combine(set(), places) == ([{"s1", "s2"}], {"s1", "s2"})
    assert combine({"s9"}, []) == ([{"s9"}], set())
    # Places of different targets do not intersect: each of them is kept.
    assert combine(set(), [{"scopes": ["a"]}, {"scopes": ["b"]}])[1] == {"a", "b"}


def graph_with(images):
    return SimpleNamespace(
        canonical_ids=lambda ids: set(ids),
        source_ids=lambda ids: set(ids),
        images_for=lambda ids: {i for s in ids for i in images.get(s, ())},
    )


def test_boost_reorders_without_injecting_or_removing():
    ranked = [{"image_id": i} for i in ["a", "b", "c", "d"]]
    graph = graph_with({"s1": {"c", "z"}, "s2": {"b", "c"}})
    result = boost(graph, ranked, [{"s1"}, {"s2"}])
    assert [r["image_id"] for r in result] == ["c", "b", "a", "d"]


def service_without_models(tmp_path, monkeypatch, scopes):
    from image_search.retrieval import listing

    monkeypatch.setenv("IMAGE_SEARCH_PAPER_FALLBACK", "true")
    result = {
        "groups": [{"results": [{"image_id": "a"}, {"image_id": "b"}], "candidates": []}],
        "timing_ms": {},
    }
    monkeypatch.setattr(listing, "search_list", Mock(return_value=result))
    service = SearchService(tmp_path)
    service.load = Mock()
    service.engine = SimpleNamespace()
    fallback = SimpleNamespace(
        settings=SimpleNamespace(timeout=1),
        scopes=Mock(return_value=scopes),
        rerank=Mock(side_effect=lambda result, tiers: result["groups"][0]["results"].reverse()),
        mark_strong=Mock(),
    )
    service.paper_fallback = Mock(return_value=fallback)
    service.paper_pool = ThreadPoolExecutor(1)
    return service, fallback


def test_fallback_reranks_only_when_no_plan(tmp_path, monkeypatch):
    details = {"mode": "relaxed"}
    service, fallback = service_without_models(
        tmp_path, monkeypatch, ([{"s1"}], details, None, {"s1"}, set())
    )
    result = service.retrieve("ảnh", None)
    assert [r["image_id"] for r in result["groups"][0]["results"]] == ["b", "a"]
    assert result["paper_fallback"] == details and "paper_wait" in result["timing_ms"]
    service.paper_fallback.reset_mock()
    service.retrieve("ảnh", object())
    service.paper_fallback.assert_not_called()


def test_mark_strong_tags_only_images_of_the_graph_scope():
    holder = SimpleNamespace(graph=graph_with({"s1": {"b"}}))
    result = {"groups": [{"results": [{"image_id": "a", "match": "related"}, {"image_id": "b"}]}]}
    PaperFallback.mark_strong(holder, result, {"s1"})
    assert result["groups"][0]["results"] == [
        {"image_id": "a", "match": "related"},
        {"image_id": "b", "match": "strong"},
    ]


@pytest.mark.parametrize(
    ("graph_scopes", "tiers", "marked"),
    [({"s1"}, [{"s1"}], True), (set(), [{"s1"}], False), ({"s9"}, [set(), {"s1"}], False)],
)
def test_only_graph_evidence_makes_paper_scope_strong(
    tmp_path, monkeypatch, graph_scopes, tiers, marked
):
    service, fallback = service_without_models(
        tmp_path, monkeypatch, (tiers, {"mode": "x"}, None, graph_scopes, set())
    )
    service.retrieve("ảnh", None)
    assert fallback.mark_strong.called is marked


def test_failed_fallback_keeps_whole_query_order(tmp_path, monkeypatch):
    service, fallback = service_without_models(tmp_path, monkeypatch, None)
    fallback.scopes.side_effect = RuntimeError("neo4j down")
    result = service.retrieve("ảnh", None)
    assert [r["image_id"] for r in result["groups"][0]["results"]] == ["a", "b"]
    assert result["paper_fallback"]["mode"] == "error"
    fallback.rerank.assert_not_called()


def test_enabled_fallback_skips_the_online_planner(tmp_path, monkeypatch):
    pytest.importorskip("openai")
    from image_search.planner import router
    from image_search.planner.heuristic import Decision

    monkeypatch.setenv("IMAGE_SEARCH_PAPER_FALLBACK", "true")
    make_client = MagicMock()
    monkeypatch.setattr(router, "make_client", make_client)
    service = SearchService(tmp_path)
    service.load = Mock()
    service.local_plan = Mock(return_value=Decision(None, "no_rule"))
    assert service.plan("bến đò có cổng chào lớn") == (None, False)
    make_client.assert_not_called()


def test_identical_step_and_fallback_texts_are_encoded_once():
    import numpy as np

    from image_search.planner.schemas import QueryPlan
    from image_search.retrieval.listing import search_list

    plan = QueryPlan.model_validate(
        {
            "query_type": "single",
            "needs_clarification": False,
            "clarification_question": None,
            "steps": [
                {
                    "id": "s1",
                    "target_id": "t1",
                    "action": "retrieve_images",
                    "search_text": "chợ",
                    "entity_mention": None,
                    "conditions": [],
                    "count": None,
                    "depends_on": [],
                }
            ],
        }
    )
    encoder = Mock()
    encoder.encode_texts.side_effect = lambda texts: (
        np.eye(len(texts), 4, dtype=np.float32),
        [{"truncated": False} for _ in texts],
    )
    engine = Mock()
    engine.settings = SimpleNamespace(list_size=20, top_k=100)
    engine.execute.return_value = {"status": "ok", "groups": [], "trace": [], "limitations": []}
    engine.search.return_value = []
    search_list(engine, encoder, "chợ", plan, "hybrid")
    encoder.encode_texts.assert_called_once_with(["chợ"])
    vectors = engine.execute.call_args[0][2]
    assert np.array_equal(vectors["s1"], np.eye(1, 4, dtype=np.float32)[0])
