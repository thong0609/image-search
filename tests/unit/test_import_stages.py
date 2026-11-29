"""Stage isolation, durable accounting and cancellation without external services."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from image_search.ingestion.offline import PipelinePaused
from image_search.ingestion.stages import StageProgress, StageQueue


def context(path):
    return SimpleNamespace(folder=path, progress=Mock())


def test_failed_batch_does_not_prevent_next_batch_and_failure_survives_resume(tmp_path):
    offline = context(tmp_path)
    progress = StageProgress(offline)
    completed = []

    def process(value):
        if value == "bad":
            raise ConnectionError("stage write failed")
        completed.append(value)

    stage = StageQueue("staging", process, progress, lambda: None)
    try:
        stage.put("bad", "bad", 2)
        stage.put("good", "good", 3)
        with pytest.raises(ConnectionError):
            stage.finish()
    finally:
        stage.close()
    assert completed == ["good"]
    restored = StageProgress(offline)
    assert restored.rows["staging"]["bad"]["failures"] == 1
    restored.update("staging", "bad", "running", 2)
    assert offline.progress.call_args.kwargs["pipeline"]["staging"]["failed"] == 2
    restored.update("staging", "bad", "completed", 2)
    summary = offline.progress.call_args.kwargs["pipeline"]["staging"]
    assert summary["completed"] == 5
    assert summary["failed"] == 0
    assert summary["failures"] == 1
    assert restored.rows["staging"]["bad"]["attempts"] == 2


def test_downstream_slow_batch_does_not_stop_upstream(tmp_path):
    release = threading.Event()
    entered = threading.Event()
    second = threading.Event()
    progress = StageProgress(context(tmp_path))

    def write(value):
        if value == 1:
            entered.set()
            assert release.wait(5)

    downstream = StageQueue("staging", write, progress, lambda: None)

    def normalize(value):
        downstream.put(str(value), value, 1)
        if value == 2:
            second.set()

    upstream = StageQueue("normalization", normalize, progress, lambda: None)
    try:
        upstream.put("1", 1, 1)
        assert entered.wait(5)
        upstream.put("2", 2, 1)
        assert second.wait(5)
        upstream.finish()
        release.set()
        downstream.finish()
    finally:
        release.set()
        upstream.close()
        downstream.close()


def test_pause_releases_producer_when_queue_is_full(tmp_path):
    paused = threading.Event()
    entered = threading.Event()
    release = threading.Event()
    producer_done = threading.Event()
    errors = []

    def check():
        if paused.is_set():
            raise PipelinePaused("admin_control")

    def process(value):
        entered.set()
        assert release.wait(5)

    stage = StageQueue("embedding", process, StageProgress(context(tmp_path)), check, capacity=1)

    def producer():
        try:
            stage.put("3", 3, 1)
        except PipelinePaused as error:
            errors.append(error)
        finally:
            producer_done.set()

    try:
        stage.put("1", 1, 1)
        assert entered.wait(5)
        stage.put("2", 2, 1)
        thread = threading.Thread(target=producer)
        thread.start()
        paused.set()
        assert producer_done.wait(5)
        thread.join()
        assert errors
    finally:
        release.set()
        stage.close()


def test_embedding_progress_deduplicates_records_when_retry_batch_changes(tmp_path):
    offline = context(tmp_path)
    progress = StageProgress(offline)
    progress.update("embedding", ["a", "b"], "failed", 2, error=ConnectionError())
    restarted = StageProgress(offline)
    # A retry can have different image batch boundaries; IDs remain per record.
    restarted.update("embedding", ["b"], "pending", 1)
    assert offline.progress.call_args.kwargs["pipeline"]["embedding"]["failed"] == 2
    restarted.update("embedding", ["b"], "completed", 1)
    result = offline.progress.call_args.kwargs["pipeline"]["embedding"]
    assert result["completed"] == 1
    assert result["failed"] == 1
    assert result["failures"] == 2
