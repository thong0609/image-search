"""Embeddings feed the graph before the image producer finishes, without real API calls."""

import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from image_search.graph.offline.extract import Settings
from image_search.ingestion.offline import ImageGraphStream


def test_graph_starts_before_next_image_batch_and_resume_reuses_checkpoints(tmp_path):
    received = threading.Event()
    requests = []

    def handler(request):
        group = json.loads(json.loads(request.content)["messages"][1]["content"])
        requests.append(group)
        received.set()
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "records": [
                                        {"record_id": r["record_id"], "triples": []}
                                        for r in group["records"]
                                    ]
                                }
                            )
                        },
                    }
                ]
            },
        )

    settings = Settings(_env_file=None, api_key="test")
    offline = SimpleNamespace(
        folder=tmp_path,
        root={"payload": {"graph": {"workers": 2, "max_requests": 10, "filename": "data.csv"}}},
        check=lambda: None,
        control=lambda: False,
        progress=Mock(),
        run=Mock(),
    )
    rows = [
        {
            "record_id": str(i),
            "entity_id": "place",
            "entity_name": "Place",
            "image_id": str(i),
            "mo_ta": "Caption",
        }
        for i in range(2)
    ]

    def client():
        return httpx.Client(
            transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1/"
        )

    sessions = []

    class Session:
        def __init__(self, offline):
            self.offline = offline
            self.responses = []
            sessions.append(self)

        def process(self, response):
            self.responses.append(response)

        def finish(self, records):
            self.offline.run(records, responses=self.responses)

        def stage(self, artifact):
            pass

        def close(self):
            pass

    with (
        patch("image_search.ingestion.offline.Settings", return_value=settings),
        patch("image_search.ingestion.normalization.NormalizationSession", Session),
        patch("image_search.graph.offline.parallel.httpx.Client", return_value=client()),
    ):
        stream = ImageGraphStream(offline)
        try:
            stream.submit(rows[:1])
            assert received.wait(5), "Graph waited for image production to finish"
            assert len(requests) == 1
            import time

            for _ in range(50):
                if sessions[-1].responses:
                    break
                time.sleep(0.01)
            assert len(sessions[-1].responses) == 1
            # The second image batch has not been submitted yet.
            stream.submit(rows[1:])
            stream.finish()
        finally:
            stream.close()
    assert len(requests) == 2
    assert len(offline.run.call_args.kwargs["responses"]) == 2
    offline.run.reset_mock()
    with (
        patch("image_search.ingestion.offline.Settings", return_value=settings),
        patch("image_search.ingestion.normalization.NormalizationSession", Session),
        patch("image_search.graph.offline.parallel.httpx.Client", return_value=client()),
    ):
        stream = ImageGraphStream(offline, rows)
        try:
            stream.finish()
        finally:
            stream.close()
    assert len(requests) == 2
    assert len(offline.run.call_args.kwargs["responses"]) == 2


def test_stream_circuit_breaker_is_shared_across_ready_batches(tmp_path):
    import queue

    from image_search.graph.offline.parallel import run_parallel

    stream = queue.Queue()
    for i in range(3):
        stream.put({"entity_id": str(i), "records": [{"record_id": str(i)}]})
    stream.put(None)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1/"
    )
    with patch("image_search.graph.offline.parallel.httpx.Client", return_value=client):
        result = run_parallel(
            [],
            tmp_path,
            Settings(_env_file=None, api_key="test"),
            100,
            workers=1,
            error_limit=3,
            backoff=0.001,
            stream=stream,
        )
    assert len(calls) == 3
    assert result["state"] == "paused"
    assert result["pause_reason"] == "consecutive_api_errors"
    assert result["completed_records"] == 0


def test_cached_mixed_batch_excludes_rejected_record_without_changing_evidence():
    import copy

    stream = ImageGraphStream.__new__(ImageGraphStream)
    stream.records = {"good": {"record_id": "good"}}
    stream.normalization = Mock()
    response = {
        "input": {"entity_id": "A", "records": [{"record_id": "good"}, {"record_id": "bad"}]},
        "output": {
            "records": [{"record_id": "good", "triples": []}, {"record_id": "bad", "triples": []}]
        },
    }
    before = copy.deepcopy(response)
    stream.normalize_batch(response)
    filtered = stream.normalization.process.call_args.args[0]
    assert filtered["input"]["records"] == [{"record_id": "good"}]
    assert filtered["output"]["records"] == [{"record_id": "good", "triples": []}]
    assert response == before


def test_finish_removes_rejected_provenance_from_old_batch_checkpoints(tmp_path):
    from image_search.files import write_json
    from image_search.graph.offline.registry import build
    from image_search.ingestion.normalization import NormalizationSession

    session = NormalizationSession.__new__(NormalizationSession)
    session.folder = tmp_path / "canonical"
    session.catalog = SimpleNamespace(vector_sources=["shared"])
    session.offline = SimpleNamespace(folder=tmp_path, progress=Mock())
    for rid in ("good", "rejected"):
        artifact = build(
            [
                {
                    "input": {
                        "entity_id": "A",
                        "records": [{"record_id": rid, "entity_name": "Nơi A"}],
                    },
                    "output": {
                        "records": [{"record_id": rid, "triples": [["Cổng A", "PART_OF", "Nơi A"]]}]
                    },
                }
            ]
        )
        write_json(session.folder / "batches" / f"{rid}.json", artifact)
    result = session.finish([{"record_id": "good"}])
    assert [r["record_id"] for r in result["sources"]] == ["good"]
    assert result["facts"][0]["record_ids"] == ["good"]
    assert all(r["record_ids"] == ["good"] for r in result["entities"])
    assert (session.folder / "batches" / "rejected.json").exists()


def test_slow_normalization_does_not_block_later_extraction(tmp_path):
    """One extraction worker must still drain batches while normalization is blocked."""
    entered = threading.Event()
    release = threading.Event()
    extracted = threading.Event()
    calls = []
    normalized = []

    def handler(request):
        group = json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(group)
        if len(calls) == 3:
            extracted.set()
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "records": [
                                        {"record_id": r["record_id"], "triples": []}
                                        for r in group["records"]
                                    ]
                                }
                            )
                        },
                    }
                ]
            },
        )

    class Session:
        def __init__(self, offline):
            pass

        def process(self, response):
            if not normalized:
                entered.set()
                assert release.wait(5)
            normalized.append(response)

        def stage(self, artifact):
            pass

        def finish(self, records):
            return records

        def close(self):
            pass

    offline = SimpleNamespace(
        folder=tmp_path,
        root={"payload": {"graph": {"workers": 1}}},
        check=lambda: None,
        control=lambda: False,
        progress=Mock(),
    )
    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1/"
    )
    with (
        patch(
            "image_search.ingestion.offline.Settings",
            return_value=Settings(_env_file=None, api_key="test"),
        ),
        patch("image_search.ingestion.normalization.NormalizationSession", Session),
        patch("image_search.graph.offline.parallel.httpx.Client", return_value=client),
    ):
        stream = ImageGraphStream(offline)
        try:
            stream.submit([{"record_id": "0", "entity_id": "0"}])
            assert entered.wait(5)
            stream.submit([{"record_id": str(i), "entity_id": str(i)} for i in (1, 2)])
            assert extracted.wait(5), "Normalization blocked extraction dispatch"
            release.set()
            assert len(stream.finish()) == 3
            assert len(normalized) == 3
        finally:
            release.set()
            stream.close()


def test_staging_failure_reuses_normalization_checkpoint(tmp_path):
    import pytest

    from image_search.graph.offline.registry import build
    from image_search.ingestion.normalization import NormalizationSession

    response = {
        "input": {"entity_id": "A", "records": [{"record_id": "1", "entity_name": "A"}]},
        "output": {"records": [{"record_id": "1", "triples": [["Cổng A", "PART_OF", "A"]]}]},
    }
    artifact = build([response])
    session = NormalizationSession.__new__(NormalizationSession)
    session.folder = tmp_path
    session.offline = SimpleNamespace(check=lambda: None)
    session.resolver = Mock()
    session.resolver.process.return_value = artifact
    session.report = Mock()
    session.stage = Mock(side_effect=[ConnectionError("Neo4j"), None])
    with pytest.raises(ConnectionError):
        session.process(response)
    session.process(response)
    session.resolver.process.assert_called_once()
    assert session.stage.call_count == 2


def test_normalization_queue_counts_only_eligible_records():
    stream = ImageGraphStream.__new__(ImageGraphStream)
    stream.records = {"good": {"record_id": "good"}}
    stream.normalization_queue = Mock()
    response = {
        "input": {"records": [{"record_id": "good"}, {"record_id": "excluded"}]},
        "output": {
            "records": [
                {"record_id": "good", "triples": []},
                {"record_id": "excluded", "triples": []},
            ]
        },
    }
    stream.enqueue_normalization(response)
    _, filtered, count = stream.normalization_queue.put.call_args.args
    assert count == 1
    assert filtered["input"]["records"] == [{"record_id": "good"}]


def test_finish_prefers_current_checkpoint_over_superseded_mixed_batch(tmp_path):
    from image_search.files import write_json
    from image_search.graph.offline.registry import build
    from image_search.ingestion.normalization import NormalizationSession

    def artifact(ids, caption):
        return build(
            [
                {
                    "input": {
                        "entity_id": "A",
                        "records": [{"record_id": rid, "entity_name": "Nơi A"} for rid in ids],
                    },
                    "output": {
                        "records": [
                            {"record_id": rid, "triples": [[caption, "PART_OF", "Nơi A"]]}
                            for rid in ids
                        ]
                    },
                }
            ]
        )

    session = NormalizationSession.__new__(NormalizationSession)
    session.folder = tmp_path / "canonical"
    session.catalog = SimpleNamespace(vector_sources=["shared"])
    session.offline = SimpleNamespace(folder=tmp_path, progress=Mock())
    write_json(session.folder / "batches/000-old.json", artifact(["good", "excluded"], "Cổng cũ"))
    write_json(session.folder / "batches/999-current.json", artifact(["good"], "Cổng mới"))
    result = session.finish([{"record_id": "good"}])
    assert len(result["sources"]) == 1
    assert len(result["facts"]) == 1
    assert "Cổng mới" in {r["name"] for r in result["entities"]}
    assert "Cổng cũ" not in {r["name"] for r in result["entities"]}
