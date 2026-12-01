from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from image_search.api.v1.auth import admin_user
from image_search.api.v1.playground import get_playground
from image_search.config import Settings
from image_search.main import create_app
from image_search.playground import PlaygroundBusy, PlaygroundService
from image_search.retrieval.keyword import prepare_bm25
from image_search.search import SearchService


@pytest.fixture
def api(tmp_path):
    app = create_app(Settings(storage_root=tmp_path, preload_search=False))
    service = Mock()
    app.dependency_overrides[admin_user] = lambda: {"role": "admin"}
    app.dependency_overrides[get_playground] = lambda: service
    with TestClient(app) as client:
        yield client, service


@pytest.mark.parametrize(
    "body",
    [
        {"text": "  "},
        {"text": "x" * 4001},
        {"text": "ảnh", "mode": "other"},
        {"text": "ảnh", "method": "other"},
        {"text": "ảnh", "api_key": "unwanted"},
    ],
)
def test_invalid_queries_do_not_call_model(api, body):
    client, service = api
    assert client.post("/v1/playground/run", json=body).status_code == 422
    service.run.assert_not_called()


def test_api_forwards_requested_mode_and_method(api):
    client, service = api
    service.run.return_value = {"planner": {"status": "ok"}, "execution": None}
    response = client.post(
        "/v1/playground/run", json={"text": "  tìm ảnh  ", "mode": "search", "method": "keyword"}
    )
    assert response.status_code == 200
    service.run.assert_called_once_with("tìm ảnh", "search", "keyword")


def test_api_errors_do_not_expose_credentials(api):
    client, service = api
    for error in (ValueError("secret credential"), ConnectionError("secret credential")):
        service.run.side_effect = error
        response = client.post("/v1/playground/run", json={"text": "ảnh"})
        assert response.status_code == 503
        assert "secret" not in response.text
    service.run.side_effect = PlaygroundBusy()
    assert client.post("/v1/playground/run", json={"text": "ảnh"}).status_code == 409


def planned(clarify=False):
    return {
        "text": "ảnh A",
        "status": "ok",
        "latency_ms": 10,
        "plan": {
            "query_type": "unclear" if clarify else "single",
            "needs_clarification": clarify,
            "clarification_question": "Nơi nào?" if clarify else None,
            "steps": []
            if clarify
            else [
                {
                    "id": "s1",
                    "target_id": "t1",
                    "action": "retrieve_images",
                    "entity_mention": None,
                    "conditions": [],
                    "count": None,
                    "search_text": "ảnh A",
                    "depends_on": [],
                }
            ],
        },
    }


@pytest.fixture
def model(monkeypatch):
    """Bộ luật của SearchService trả kế hoạch; playground không có đường gọi LLM."""
    from image_search.planner.heuristic import Decision
    from image_search.planner.schemas import QueryPlan

    rules = Mock(return_value=Decision(QueryPlan.model_validate(planned()["plan"]), "rule"))
    monkeypatch.setattr(SearchService, "local_plan", rules)
    rules.plan_with = lambda raw: setattr(
        rules, "return_value", Decision(None if raw is None else QueryPlan.model_validate(raw), "x")
    )
    return rules


def test_planner_only_does_not_load_encoder_or_retrieval(model):
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    service.search.retrieve = Mock(side_effect=AssertionError("Không chạy retrieval"))
    result = service.run("ảnh A", "planner", "hybrid")
    assert result["planner"]["status"] == "ok"
    assert result["planner"]["route"] == "heuristic"
    assert result["execution"] is None
    model.assert_called_once_with("ảnh A")
    service.search.load.assert_called_once_with(False)


def test_playground_never_creates_an_llm_client(model, monkeypatch):
    pytest.importorskip("openai")
    from image_search.planner import router

    monkeypatch.setattr(router, "make_client", Mock(side_effect=AssertionError("Không gọi LLM")))
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    for raw in (planned()["plan"], None):
        model.plan_with(raw)
        assert service.run("ảnh A", "planner", "hybrid")["planner"]["input_tokens"] == 0


def listing_engine(strict):
    engine = Mock()
    engine.settings.list_size, engine.settings.top_k = 20, 100
    engine.settings.keyword_match_coverage = 0.75
    engine.settings.place_expansion = 0
    engine.keyword = prepare_bm25([{"image_id": "image2", "text": "Cửa hàng C"}], 1.2, 0.75)
    engine.execute.return_value = strict
    engine.search.return_value = [{"image_id": "image2", "score": 0.1}]
    engine.catalog.records = {
        "image1": [
            {"entity_id": "A", "entity_name": "Cửa hàng A", "mo_ta": "Bên trong"},
            {"entity_id": "B", "entity_name": "Cửa hàng B", "mo_ta": "Khác"},
        ],
        "image2": [{"entity_id": "C", "entity_name": "Cửa hàng C", "mo_ta": "Chung"}],
    }
    return engine


def test_query_without_rule_plan_still_lists_images_from_the_whole_query(model, monkeypatch):
    monkeypatch.setenv("IMAGE_SEARCH_PAPER_FALLBACK", "false")
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    service.search.engine = listing_engine(None)
    model.plan_with(None)
    result = service.run("ảnh A", "search", "keyword")
    service.search.engine.execute.assert_not_called()
    assert result["planner"]["route"] == "whole_query"
    execution = result["execution"]
    assert execution["status"] == "fallback_results"
    assert execution["groups"][0]["results"][0]["entity_names"] == ["Cửa hàng C"]


def test_clarification_does_not_trigger_retrieval(model):
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    service.search.retrieve = Mock(side_effect=AssertionError("Không chạy retrieval"))
    model.plan_with(planned(clarify=True)["plan"])
    assert service.run("ảnh A", "search", "hybrid")["execution"]["status"] == "needs_clarification"


def test_keyword_search_uses_pipeline_and_provides_same_origin_image_urls(model):
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    found = [{"image_id": "image1", "score": 0.2}]
    service.search.engine = listing_engine(
        {
            "status": "candidate_results",
            "trace": [],
            "groups": [
                {
                    "target_id": "t1",
                    "status": "candidates",
                    "entity_scope": ["A"],
                    "candidates": found,
                    "results": found,
                    "verification_status": "trusted_metadata_scope",
                }
            ],
        }
    )
    result = service.run("ảnh A", "search", "keyword")
    assert {c.args for c in service.search.load.call_args_list} == {(False,)}
    assert service.search.engine.execute.call_args.args[1:] == ("keyword", {})
    image, other = result["execution"]["groups"][0]["results"]
    assert other["entity_names"] == ["Cửa hàng C"] and other["source"] == "query"
    assert image["image_url"] == "/v1/images/image1/thumbnail"
    assert image["entity_names"] == ["Cửa hàng A"]
    assert image["caption"] == "Bên trong"
    assert "local_path" not in str(result)


def test_busy_service_prevents_duplicate_runs(model):
    service = PlaygroundService(SearchService("/unused"))
    service.lock.acquire()
    try:
        with pytest.raises(PlaygroundBusy):
            service.run("ảnh A", "planner", "hybrid")
    finally:
        service.lock.release()
    model.assert_not_called()


def test_retrieval_failure_preserves_plan_without_leaking_error(model):
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    service.search.retrieve = Mock(side_effect=ConnectionError("secret database address"))
    result = service.run("ảnh A", "search", "hybrid")
    assert result["planner"]["status"] == "ok"
    assert result["planner"]["plan"]
    assert result["execution"]["status"] == "execution_error"
    assert result["execution"]["groups"] == []
    assert "secret" not in str(result)


def test_paper_fallback_skips_the_model_and_searches_without_a_plan(model, monkeypatch):
    monkeypatch.setenv("IMAGE_SEARCH_PAPER_FALLBACK", "true")
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    service.search.retrieve = Mock(
        return_value={"groups": [], "timing_ms": {"embedding": 0, "retrieval": 0}}
    )
    model.plan_with(None)
    result = service.run("bến đò có cổng chào lớn", "search", "hybrid")
    assert result["planner"]["route"] == "paper_fallback" and result["planner"]["plan"] is None
    service.search.retrieve.assert_called_once_with("bến đò có cổng chào lớn", None, "hybrid")


def test_other_time_excludes_steps_that_are_reported_separately(model):
    service = PlaygroundService(SearchService("/unused"))
    service.search.load = Mock()
    timing = {"embedding": 50, "retrieval": 40, "preparation": 30, "paper_wait": 20, "rerank": 100}
    service.search.retrieve = Mock(return_value={"groups": [], "timing_ms": dict(timing)})
    result = service.run("ảnh A", "search", "hybrid")
    assert result["timing_ms"]["rerank"] == 100
    assert 0 <= result["timing_ms"]["startup"] < 50
