"""Real PostgreSQL transactions in a disposable schema; no production rows touched."""

import os
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient

from image_search.adapters.postgres.database import create_database_engine
from image_search.adapters.postgres.schema import metadata
from image_search.auth.service import AuthService
from image_search.config import Settings
from image_search.main import create_app

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_AUTH_INTEGRATION") != "1", reason="Requires local PostgreSQL"
)
PASSWORD = "test-only-password-1234"


@pytest.fixture
def accounts(tmp_path):
    settings = Settings(auth_private_key=tmp_path / "private.pem", preload_search=False)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    settings.auth_private_key.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    base = create_database_engine(settings)
    schema = "test_auth_" + uuid4().hex
    with base.begin() as conn:
        conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
    engine = sa.create_engine(
        settings.database_url.get_secret_value(),
        connect_args={"options": f"-csearch_path={schema}"},
    )
    metadata.create_all(engine)
    service = AuthService(engine, settings)
    try:
        yield service, settings
    finally:
        engine.dispose()
        with base.begin() as conn:
            conn.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
        base.dispose()


def add(service, email="user@example.com", role="user"):
    return service.create_user(email, "Test", PASSWORD, role)


def test_csv_admission_preview_idempotency_and_retry(accounts):
    import csv
    import io

    from image_search.baseline.records import REQUIRED_COLUMNS
    from image_search.ingestion.service import Imports
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    library = Library(service.engine, settings.auth_private_key)
    library.bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=REQUIRED_COLUMNS)
    writer.writeheader()
    writer.writerow(
        {
            k: {
                "entity_id": "E",
                "entity_name": "Place",
                "approve": "yes",
                "image_url": "https://example.com/image.jpg",
            }.get(k, "")
            for k in REQUIRED_COLUMNS
        }
    )
    data = stream.getvalue().encode()
    imports = Imports(service.engine)
    root = imports.submit(data, COLLECTION, UUID(admin["id"]), "same-request")
    assert imports.submit(data, COLLECTION, UUID(admin["id"]), "same-request") == root
    report = imports.report(UUID(root), True)
    assert report["counts"] == {"pending": 1}
    with pytest.raises(HTTPException, match="IDEMPOTENCY_CONFLICT"):
        imports.submit(data + b"\n", COLLECTION, UUID(admin["id"]), "same-request")
    app = create_app(settings)
    from image_search.api.v1.auth import admin_user

    app.dependency_overrides[admin_user] = lambda: {"id": UUID(admin["id"]), "role": "admin"}
    with TestClient(app) as client:
        app.state.auth = service
        preview = client.post(
            "/v1/admin/imports/preview", files={"file": ("data.csv", data, "text/csv")}
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["counts"] == {"pending": 1}


def csv_data():
    import csv
    import io

    from image_search.baseline.records import REQUIRED_COLUMNS

    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=REQUIRED_COLUMNS)
    writer.writeheader()
    writer.writerow(
        {
            k: {
                "entity_id": "E",
                "entity_name": "Place",
                "approve": "yes",
                "image_url": "https://example.com/image.jpg",
            }.get(k, "")
            for k in REQUIRED_COLUMNS
        }
    )
    return stream.getvalue().encode()


def test_graph_job_control_and_admin_audit_api(accounts, tmp_path):
    from image_search.adapters.postgres.schema import jobs
    from image_search.api.v1.auth import admin_user
    from image_search.files import write_json
    from image_search.ingestion.service import Imports
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    settings.storage_root = tmp_path / "objects"
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    app = create_app(settings)
    app.dependency_overrides[admin_user] = lambda: {"id": UUID(admin["id"]), "role": "admin"}
    with TestClient(app) as client:
        app.state.auth = service
        response = client.post(
            "/v1/admin/imports",
            files={"file": ("data.csv", csv_data(), "text/csv")},
            data={
                "collection_id": str(COLLECTION),
                "graph_enabled": "true",
                "graph_workers": "16",
                "graph_max_requests": "30",
            },
            headers={"Idempotency-Key": "graph-test"},
        )
        assert response.status_code == 202, response.text
        root = UUID(response.json()["import_id"])
        report = client.get(f"/v1/admin/imports/{root}").json()
        assert report["graph"]["workers"] == 16
        assert report["graph"]["enabled"] is True
        assert "max_requests" not in report["graph"]
        assert (
            client.post(f"/v1/admin/imports/{root}/control", json={"action": "pause"}).json()[
                "status"
            ]
            == "paused"
        )
        assert (
            client.post(f"/v1/admin/imports/{root}/control", json={"action": "resume"}).json()[
                "status"
            ]
            == "pending"
        )
        folder = settings.storage_root / "imports" / str(root) / "offline" / "extract" / "responses"
        write_json(
            folder / "one.json", {"input": {"records": []}, "output": {"records": []}, "usage": {}}
        )
        assert client.get(f"/v1/admin/imports/{root}/graph-results").json()["total_batches"] == 1
        with service.engine.begin() as conn:
            conn.execute(jobs.update().where(jobs.c.id == root).values(status="running"))
        assert (
            client.post(f"/v1/admin/imports/{root}/control", json={"action": "cancel"}).json()[
                "status"
            ]
            == "pausing"
        )
        assert Imports(service.engine).report(root)["pipeline"]["control"] == "cancel"
        from image_search.adapters.postgres.schema import search_configs

        with service.engine.begin() as conn:
            conn.execute(
                search_configs.update()
                .where(search_configs.c.status == "active")
                .values(maintenance={"writes_blocked": True, "import_id": str(root)})
            )
        # A second file can queue while the first import owns the publication gate.
        queued = Imports(service.engine).submit(
            csv_data(), COLLECTION, UUID(admin["id"]), "next-file"
        )
        assert queued != str(root)


def test_offline_bridge_runs_shared_pipeline_and_persists_progress(accounts, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    import httpx
    import numpy as np
    from qdrant_client import QdrantClient

    from image_search.adapters.postgres.schema import jobs
    from image_search.adapters.qdrant.vectors import save_metadata
    from image_search.graph.offline.extract import Settings as ExtractionSettings
    from image_search.graph.offline.normalize import IncrementalNormalizer
    from image_search.ingestion.offline import OfflineImport
    from image_search.ingestion.service import Imports
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    settings.storage_root = tmp_path
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    uid = UUID(
        Imports(service.engine).submit(
            csv_data(),
            COLLECTION,
            UUID(admin["id"]),
            "bridge",
            graph={"enabled": True, "workers": 16, "filename": "data.csv"},
        )
    )
    with service.engine.connect() as conn:
        root = dict(conn.execute(sa.select(jobs).where(jobs.c.id == uid)).mappings().one())
    client = QdrantClient(":memory:")
    index = {
        "shape": [1, 2],
        "config": {"model": "fake", "revision": "fixed"},
        "processor_sha256": "p",
        "search_metadata_sha256": "m",
    }
    save_metadata(client, "image_search_siglip2_v1", index)
    encoder = SimpleNamespace(
        dimensions=2,
        index=index,
        vector_store=SimpleNamespace(client=client),
        encode_texts=lambda texts: (
            np.array([[1.0, 0.0]] * len(texts)),
            [{"truncated": False}] * len(texts),
        ),
        close=Mock(),
    )
    monkeypatch.setattr(
        "image_search.ingestion.normalization.create_qdrant_client", lambda *a, **k: client
    )
    monkeypatch.setattr("image_search.ingestion.normalization.LazyEncoder", lambda *a: encoder)
    monkeypatch.setattr("image_search.adapters.neo4j.client.create_graph_driver", lambda *a: Mock())
    monkeypatch.setattr(
        "image_search.adapters.neo4j.store.GraphStore.export",
        lambda self: {"entities": [], "relations": []},
    )
    staged = Mock()
    monkeypatch.setattr("image_search.graph.offline.staging.stage_batch", staged)
    extraction_settings = ExtractionSettings(_env_file=None, api_key="test")
    monkeypatch.setattr(
        "image_search.ingestion.normalization.Settings", lambda **k: extraction_settings
    )
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"match_id":null,"definition":""}'},
                    }
                ]
            },
        )
    )
    monkeypatch.setattr(
        "image_search.ingestion.normalization.IncrementalNormalizer",
        lambda *a, **k: IncrementalNormalizer(*a, **k, transport=transport),
    )
    record = {
        "record_id": "new",
        "entity_id": "E",
        "entity_name": "Place",
        "image_id": "image",
        "mo_ta": "Door of Place",
    }
    response = {
        "input": {"entity_id": "E", "records": [record]},
        "output": {
            "records": [{"record_id": "new", "triples": [["Door of Place", "PART_OF", "Place"]]}]
        },
    }
    OfflineImport(service.engine, settings, root).run([record], responses=[response])
    result = Imports(service.engine).report(uid)["pipeline"]
    assert result["graph_status"] == "staged"
    assert result["entities"] == 2 and result["facts"] == 1
    assert result["normalization"]["completed"] == 3
    assert staged.call_count == 1
    encoder.close.assert_called_once()


@pytest.mark.parametrize("has_download_error", [False, True])
def test_worker_pause_resume_keeps_staging_and_delays_publication(
    accounts, monkeypatch, tmp_path, has_download_error
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from qdrant_client import QdrantClient, models

    from image_search.adapters.postgres.schema import jobs, search_configs
    from image_search.adapters.qdrant.vectors import point_id
    from image_search.ingestion.offline import OfflineImport, PipelinePaused
    from image_search.ingestion.service import Imports
    from image_search.ingestion.worker import ImportWorker
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    settings.storage_root = tmp_path
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    imports = Imports(service.engine)
    uid = UUID(
        imports.submit(
            csv_data(),
            COLLECTION,
            UUID(admin["id"]),
            "worker",
            graph={"enabled": True, "workers": 16, "max_requests": 30},
        )
    )
    publications = []

    class Publisher:
        def __init__(self, *args):
            pass

        def base_index(self):
            return {"shape": [1, 2]}

        def active(self):
            return {"vector_index": {}}

        def publish(self, stage):
            publications.append(stage)
            with service.engine.begin() as conn:
                conn.execute(
                    jobs.update()
                    .where(jobs.c.parent_id == uid, jobs.c.status == "running")
                    .values(status="succeeded")
                )

    monkeypatch.setattr("image_search.ingestion.publish.Publisher", Publisher)
    monkeypatch.setattr(
        "image_search.embedding.index.load_index",
        lambda **kw: (None, {}, SimpleNamespace(payloads={}, client=Mock())),
    )

    def prepare(self, item, root):
        return {
            "record": {**item["payload"]["record"], "record_id": "record", "image_id": "image"},
            "image": {"image_id": "image"},
        }

    def encode(self, rows, stage, *args):
        self.client.upsert(
            stage,
            [
                models.PointStruct(id=point_id(str(item["id"])), vector=[1.0, 0.0], payload=data)
                for item, data in rows
            ],
        )

    monkeypatch.setattr(ImportWorker, "prepare", prepare)
    monkeypatch.setattr(ImportWorker, "encode", encode)
    attempts = []

    def run(self, records):
        attempts.append(records)
        if len(attempts) == 1:
            raise PipelinePaused("consecutive_api_errors")
        self.progress("graph_staged", graph_status="staged")

    monkeypatch.setattr(OfflineImport, "run", run)
    from contextlib import closing

    class Stream:
        def __init__(self, offline, records, progress=None):
            self.offline = offline
            self.records = list(records)

        def check(self):
            self.offline.check()

        def submit(self, records):
            self.records.extend(records)

        def finish(self):
            self.offline.run(list({r["record_id"]: r for r in self.records}.values()))

        def close(self):
            pass

    monkeypatch.setattr("image_search.ingestion.worker.ImageGraphStream", Stream)
    with closing(QdrantClient(":memory:")) as client:
        worker = ImportWorker(service.engine, client, settings)
        assert (
            worker.process_next()
        )  # Exercise isolated schema without competing for the live worker lock.
        assert imports.report(uid)["status"] == "paused"
        assert publications == []
        assert client.count(f"image_search_import_{uid.hex}").count == 1
        with service.engine.connect() as conn:
            maintenance = conn.scalar(
                sa.select(search_configs.c.maintenance).where(search_configs.c.status == "active")
            )
        assert not maintenance["writes_blocked"]
        imports.control(uid, "resume")
        assert (
            worker.process_next()
        )  # Exercise isolated schema without competing for the live worker lock.
        assert imports.report(uid)["status"] == "ready_to_publish"
        assert publications == []
        assert attempts[0] == attempts[1]
        assert not worker.process_next()  # Waiting for admin does not schedule work.
        if has_download_error:
            with service.engine.begin() as conn:
                conn.execute(
                    jobs.insert().values(
                        id=uuid4(),
                        parent_id=uid,
                        type="csv_item",
                        status="failed",
                        dedupe_key="failed-extra",
                        payload={"line": 2, "record": {}},
                        last_error="HTTP 403",
                        result={"retryable": True, "stage": "download"},
                    )
                )
        imports.control(uid, "publish")
        assert worker.process_next()
        assert imports.report(uid)["status"] == (
            "completed_with_errors" if has_download_error else "succeeded"
        )
        assert len(publications) == 1
        assert len(attempts) == 2  # Publish does not repeat extraction/normalization.
        with pytest.raises(HTTPException):
            imports.control(uid, "publish")


def test_batch_totals_merge_sources_and_separate_api_errors(accounts):
    from image_search.adapters.postgres.schema import jobs
    from image_search.ingestion.service import Imports
    from image_search.ingestion.tracking import BatchTracking
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    group = uuid4()
    imports = Imports(service.engine)
    roots = [
        UUID(
            imports.submit(csv_data(), COLLECTION, UUID(admin["id"]), f"group-{i}", group_id=group)
        )
        for i in range(3)
    ]
    with service.engine.begin() as conn:
        for root, status in zip(roots, ["succeeded", "failed", "skipped"], strict=True):
            conn.execute(
                jobs.update()
                .where(jobs.c.parent_id == root)
                .values(
                    status=status,
                    result={
                        "stage": "unchanged" if status == "skipped" else "published",
                        "retryable": status == "failed",
                    },
                )
            )
            conn.execute(
                jobs.update()
                .where(jobs.c.id == root)
                .values(
                    status="failed" if status == "failed" else "succeeded",
                    result={"extraction": {"api_errors": 5, "requests": 6}},
                )
            )
    tracker = BatchTracking(service.engine)
    result = tracker.report(group)
    assert result["total"] == 3
    assert result["processed"] == 3
    assert result["counts"]["succeeded"] == 1
    assert result["counts"]["failed"] == 1
    assert result["counts"]["skipped"] == 1
    assert result["metrics"]["api_errors"] == 15
    assert result["file_count"] == 3
    assert result["work_total"] == 3  # unchanged is reusable, not excluded input
    assert result["published"] == 1
    assert result["item_total"] == 1  # Default detail view contains only failed records.
    assert tracker.recent()[0]["batch_id"] == str(group)
    assert tracker.control(group, "resume")["applied"] == 1
    assert tracker.report(group)["counts"]["pending"] == 1


def test_unchanged_image_is_not_finished_while_graph_is_pending(accounts):
    from image_search.adapters.postgres.schema import jobs
    from image_search.ingestion.service import Imports
    from image_search.ingestion.tracking import BatchTracking
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    uid = UUID(
        Imports(service.engine).submit(
            csv_data(), COLLECTION, UUID(admin["id"]), "unchanged-graph", graph={"enabled": True}
        )
    )
    with service.engine.begin() as conn:
        conn.execute(jobs.update().where(jobs.c.id == uid).values(status="retry_wait"))
        conn.execute(
            jobs.update()
            .where(jobs.c.parent_id == uid)
            .values(status="skipped", result={"stage": "unchanged"})
        )
    tracking = BatchTracking(service.engine)
    result = tracking.report(uid, "running")
    assert result["processed"] == 0
    assert result["counts"]["skipped"] == 0
    assert result["counts"]["running"] == 1
    assert result["items"][0]["status"] == "running"
    assert result["unchanged"] == 1


@pytest.mark.parametrize("action,retries", [("resume_only", False), ("resume", True)])
def test_resume_mode_preserves_or_retries_failed_records(accounts, action, retries):
    from image_search.adapters.postgres.schema import jobs
    from image_search.ingestion.service import Imports
    from image_search.ingestion.tracking import BatchTracking
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    imports = Imports(service.engine)
    group = uuid4()
    root = UUID(
        imports.submit(csv_data(), COLLECTION, UUID(admin["id"]), "resume-modes", group_id=group)
    )
    error_result = {"stage": "download", "retryable": True}
    with service.engine.begin() as conn:
        conn.execute(
            jobs.update()
            .where(jobs.c.id == root)
            .values(status="retry_wait", result={"control": "pause", "stage": "normalization"})
        )
        conn.execute(
            jobs.update()
            .where(jobs.c.parent_id == root)
            .values(status="failed", attempts=3, last_error="HTTP 403", result=error_result)
        )
    result = BatchTracking(service.engine).control(group, action)
    assert result["applied"] == 1
    with service.engine.connect() as conn:
        parent = conn.execute(sa.select(jobs).where(jobs.c.id == root)).mappings().one()
        child = conn.execute(sa.select(jobs).where(jobs.c.parent_id == root)).mappings().one()
    assert parent["status"] == "pending"
    assert "control" not in parent["result"]
    assert child["status"] == ("pending" if retries else "failed")
    assert child["attempts"] == 3
    assert child["last_error"] == "HTTP 403"
    assert child["result"] == error_result


def test_publish_control_requires_prepared_job_and_admin(accounts):
    from image_search.adapters.postgres.schema import jobs
    from image_search.api.v1.auth import admin_user
    from image_search.ingestion.service import Imports
    from image_search.ingestion.tracking import BatchTracking
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    imports = Imports(service.engine)
    root = UUID(imports.submit(csv_data(), COLLECTION, UUID(admin["id"]), "manual-publication"))
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.auth = service
        assert (
            client.post(
                f"/v1/admin/imports/batches/{root}/control", json={"action": "publish"}
            ).status_code
            == 401
        )
        app.dependency_overrides[admin_user] = lambda: {"id": UUID(admin["id"]), "role": "admin"}
        assert (
            client.post(
                f"/v1/admin/imports/batches/{root}/control", json={"action": "publish"}
            ).status_code
            == 409
        )
        with service.engine.begin() as conn:
            conn.execute(
                jobs.update()
                .where(jobs.c.id == root)
                .values(
                    status="retry_wait", result={"stage": "ready_to_publish", "publish_ready": True}
                )
            )
            conn.execute(
                jobs.update()
                .where(jobs.c.parent_id == root)
                .values(status="running", result={"stage": "staged"})
            )
        report = BatchTracking(service.engine).report(root)
        assert report["can_publish"] and not report["can_resume"]
        assert report["status"] == "ready_to_publish"
        response = client.post(
            f"/v1/admin/imports/batches/{root}/control", json={"action": "publish"}
        )
        assert response.status_code == 202
        assert imports.report(root)["pipeline"]["publish_requested"] is True
        assert (
            client.post(
                f"/v1/admin/imports/batches/{root}/control", json={"action": "publish"}
            ).status_code
            == 409
        )


def test_pipeline_tracking_keeps_failures_and_sums_both_retry_stages(accounts):
    from image_search.adapters.postgres.schema import jobs
    from image_search.ingestion.service import Imports
    from image_search.ingestion.tracking import BatchTracking
    from image_search.library import COLLECTION, Library

    service, settings = accounts
    admin = add(service, role="admin")
    Library(service.engine, settings.auth_private_key).bootstrap(
        {"index_sha256": "x", "search_metadata_sha256": "m", "config": {}, "image_ids": ["a"]}
    )
    uid = UUID(
        Imports(service.engine).submit(csv_data(), COLLECTION, UUID(admin["id"]), "tracking-stages")
    )
    result = {
        "stage": "images_graph",
        "pipeline": {
            "normalization": {
                "pending": 2,
                "running": 1,
                "completed": 3,
                "failed": 1,
                "failures": 4,
            }
        },
        "extraction": {"retry_waiting": 2, "in_flight": 3, "api_errors": 5, "requests": 10},
        "normalization": {"retry_waiting": 4, "in_flight": 5, "api_errors": 6, "requests": 20},
    }
    with service.engine.begin() as conn:
        conn.execute(jobs.update().where(jobs.c.id == uid).values(status="running", result=result))
    tracking = BatchTracking(service.engine)
    report = tracking.report(uid)
    assert report["metrics"]["retry_waiting"] == 6
    assert report["metrics"]["in_flight"] == 8
    assert report["pipeline"]["normalization"]["retry_waiting"] == 4
    with service.engine.begin() as conn:
        conn.execute(jobs.update().where(jobs.c.id == uid).values(status="retry_wait"))
    report = tracking.report(uid)
    assert report["metrics"]["retry_waiting"] == report["metrics"]["in_flight"] == 0
    assert report["pipeline"]["normalization"]["running"] == 0
    assert report["pipeline"]["normalization"]["failures"] == 4
    assert report["metrics"]["requests"] == 30
