from threading import Event
from unittest.mock import MagicMock, Mock, call

from fastapi.testclient import TestClient

from image_search.api.v1.health import get_readiness
from image_search.config import Settings
from image_search.main import create_app
from image_search.preparation import SearchPreparation
from image_search.search import SearchService


class Healthy:
    def check(self):
        return {"postgres": True, "qdrant": True, "storage": True}


def test_startup_prepares_once_and_rejects_search_until_ready(tmp_path, monkeypatch):
    entered, release = Event(), Event()
    calls = []

    def prepare(self):
        calls.append(self)
        entered.set()
        release.wait(5)

    monkeypatch.setattr(SearchService, "prepare", prepare)
    app = create_app(Settings(storage_root=tmp_path))
    app.dependency_overrides[get_readiness] = Healthy
    with TestClient(app) as client:
        try:
            assert entered.wait(2)
            assert client.get("/health/live").status_code == 200
            assert client.get("/health/search").json() == {"status": "preparing"}
            assert client.get("/health/ready").status_code == 503
            response = client.post("/v1/search", json={"query": "ảnh"})
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "SEARCH_PREPARING"
            assert response.headers["retry-after"] == "1"
            release.set()
            assert app.state.preparation.done.wait(2)
            assert client.get("/health/search").json() == {"status": "ready"}
            assert client.get("/health/ready").status_code == 200
            assert len(calls) == 1
        finally:
            release.set()


def test_failed_preparation_does_not_report_ready_or_expose_error(tmp_path, monkeypatch):
    def prepare(self):
        raise RuntimeError("private path and credential")

    monkeypatch.setattr(SearchService, "prepare", prepare)
    app = create_app(Settings(storage_root=tmp_path))
    app.dependency_overrides[get_readiness] = Healthy
    with TestClient(app) as client:
        assert app.state.preparation.done.wait(2)
        response = client.get("/health/search")
        assert response.json() == {"status": "failed"}
        assert "private" not in response.text
        assert client.get("/health/ready").status_code == 503
        assert client.post("/v1/search", json={"query": "ảnh"}).status_code == 503


def test_preparation_warms_text_encoder_and_retrieval_without_planner(tmp_path):
    service = SearchService(tmp_path)
    service.load = Mock()
    service.encoder = Mock()
    service.encoder.encode_texts.return_value = (["vector"], [{}])
    service.engine = Mock()
    service.engine.settings.rerank_model = ""
    service.plan = Mock(side_effect=AssertionError("No paid planner during startup"))
    preparation = SearchPreparation(service)
    preparation.close()
    assert preparation.status == "ready"
    assert service.load.call_args_list[0] == call(refresh=True)
    assert service.encoder.encode_texts.call_args_list[0] == call(["ảnh"])
    assert service.engine.search.call_args_list[0] == call("ảnh", "vector", "hybrid", 1)
    service.plan.assert_not_called()


def test_published_snapshot_is_warmed_without_search_request():
    from types import SimpleNamespace

    active = [1]
    loaded = [None]
    second_started, release, second_done = Event(), Event(), Event()
    calls = []

    def prepare():
        version = active[0]
        calls.append(version)
        if version == 2:
            second_started.set()
            assert release.wait(3)
        loaded[0] = version
        if version == 2:
            second_done.set()

    service = SimpleNamespace(prepare=prepare, snapshot_changed=lambda: loaded[0] != active[0])
    preparation = SearchPreparation(service, poll_seconds=0.01)
    try:
        assert preparation.done.wait(2)
        active[0] = 2
        assert second_started.wait(2)  # No request/status polling triggers the reload.
        assert preparation.status == "preparing"
        release.set()
        assert second_done.wait(2)
        assert preparation.done.wait(2)
        assert preparation.status == "ready"
        assert calls == [1, 2]
    finally:
        release.set()
        preparation.close()


def test_snapshot_change_during_warmup_does_not_report_ready():
    from types import SimpleNamespace

    active = [1]
    loaded = [None]
    entered, release = Event(), Event()

    def prepare():
        version = active[0]
        entered.set()
        release.wait(3)
        loaded[0] = version

    service = SimpleNamespace(prepare=prepare, snapshot_changed=lambda: loaded[0] != active[0])
    preparation = SearchPreparation(service, poll_seconds=10)
    try:
        assert entered.wait(2)
        active[0] = 2
        release.set()
        assert preparation.done.wait(2)
        assert preparation.status == "preparing"
    finally:
        release.set()
        preparation.close()


def test_same_encoder_is_reused_when_published_collection_changes(tmp_path, monkeypatch):
    from types import SimpleNamespace

    service = SearchService(tmp_path)
    index = {
        "config": {"model": "model", "revision": "fixed"},
        "processor_sha256": "p",
        "shape": [1, 2],
    }
    old_encoder = SimpleNamespace(index=index, vector_store=SimpleNamespace(client=Mock()))
    service.encoder = old_encoder
    service.engine = SimpleNamespace(
        vector_store=SimpleNamespace(collection="old", client=Mock()),
        graph_store=SimpleNamespace(driver=Mock()),
    )
    service.loaded_config_id = "old"
    active = {"id": "new", "vector_index": {"collection": "new"}, "graph_config": {}}
    service.library = MagicMock()
    service.library.active_config.return_value = active
    engine = SimpleNamespace(
        vector_store=SimpleNamespace(collection="new", client=Mock()),
        graph_store=SimpleNamespace(planner_entities=[]),
    )
    monkeypatch.setattr(
        "image_search.retrieval.runtime.load_engine",
        lambda *args, **kw: (engine, {"images": []}, index),
    )
    constructor = Mock(side_effect=AssertionError("Should not reload model"))
    monkeypatch.setattr("image_search.embedding.siglip2.Siglip2Embedding", constructor)
    service.load(refresh=True)
    assert service.encoder is old_encoder
    assert service.encoder.vector_store is engine.vector_store
    assert service.loaded_config_id == "new"
    constructor.assert_not_called()


def test_search_cannot_trigger_lazy_model_reload_after_publication(tmp_path):
    from types import SimpleNamespace

    import pytest

    service = SearchService(tmp_path)
    service.background_preparation = True
    service.refresh_requested = Mock()
    service.engine = SimpleNamespace(vector_store=SimpleNamespace(collection="old"))
    service.loaded_config_id = "old"
    service.library = MagicMock()
    service.library.active_config.return_value = {
        "id": "new",
        "vector_index": {"collection": "new"},
        "graph_config": {},
    }
    with pytest.raises(ValueError, match="chuẩn bị ở nền"):
        service.load()
    service.refresh_requested.assert_called_once()


def test_request_warm_up_never_calls_the_paid_planner_or_blocks_readiness(tmp_path):
    service = SearchService(tmp_path)
    service.load = Mock()
    service.prepare = Mock()
    service.plan = Mock(side_effect=AssertionError("No paid planner during warm-up"))
    service.retrieve = Mock(side_effect=RuntimeError("cold dependency"))
    preparation = SearchPreparation(service)
    preparation.close()
    assert preparation.status == "ready"
    service.retrieve.assert_called_once_with(SearchService.WARMUP_QUERY, None)
    service.plan.assert_not_called()
