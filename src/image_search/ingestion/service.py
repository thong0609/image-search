"""CSV admission and progress backed by the existing jobs table."""

from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa

from image_search.adapters.postgres.schema import collections, jobs, search_configs
from image_search.auth.service import fail
from image_search.ingestion.csv_input import digest, parse_csv


class Imports:
    def __init__(self, engine):
        self.engine = engine

    def submit(self, data, collection_id, actor, key, graph=None, group_id=None):
        rows = parse_csv(data)
        request_hash = digest([str(collection_id), digest(data.hex()), graph or {}])
        if group_id:
            request_hash = digest([request_hash, str(group_id)])
        with self.engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(1948602)"))
            config = (
                conn.execute(sa.select(search_configs).where(search_configs.c.status == "active"))
                .mappings()
                .first()
            )
            if not config:
                fail("CATALOG_NOT_READY", "Kho ảnh chưa sẵn sàng.", 503)
            # Queuing a job does not write image projections; another import may own the gate.
            if config["maintenance"].get("writes_blocked") and not config["maintenance"].get(
                "import_id"
            ):
                fail("MAINTENANCE_MODE", "Kho ảnh đang công bố dữ liệu. Hãy thử lại sau.", 503)
            if not conn.scalar(
                sa.select(collections.c.id).where(
                    collections.c.id == collection_id, collections.c.status == "active"
                )
            ):
                fail("INVALID_COLLECTION", "Collection không hợp lệ.", 422)
            dedupe = f"csv:{actor}:{key}"
            existing = (
                conn.execute(sa.select(jobs).where(jobs.c.dedupe_key == dedupe)).mappings().first()
            )
            if existing:
                if existing["request_hash"] != request_hash:
                    fail("IDEMPOTENCY_CONFLICT", "Mã nhập đã dùng với file khác.", 409)
                return str(existing["id"])
            root = uuid4()
            conn.execute(
                jobs.insert().values(
                    id=root,
                    type="csv_import",
                    dedupe_key=dedupe,
                    request_hash=request_hash,
                    created_by=actor,
                    payload={
                        "collection_id": str(collection_id),
                        "total": len(rows),
                        "graph": graph or {},
                        "group_id": str(group_id) if group_id else str(root),
                    },
                )
            )
            conn.execute(
                jobs.insert(),
                [
                    dict(
                        id=uuid4(),
                        parent_id=root,
                        type="csv_item",
                        dedupe_key=f"{root}:{r['line']}",
                        created_by=actor,
                        status=r["status"],
                        last_error=r["error"],
                        payload=r,
                        result={"stage": "validation", "retryable": False} if r["error"] else {},
                    )
                    for r in rows
                ],
            )
        return str(root)

    def report(self, root, details=False):
        with self.engine.connect() as conn:
            job = (
                conn.execute(sa.select(jobs).where(jobs.c.id == root, jobs.c.type == "csv_import"))
                .mappings()
                .first()
            )
            if not job:
                fail("RESOURCE_NOT_FOUND", "Không tìm thấy lượt nhập.", 404)
            rows = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.parent_id == root, jobs.c.type == "csv_item")
                    .order_by(jobs.c.created_at, jobs.c.id)
                )
                .mappings()
                .all()
            )
            result = {
                "import_id": str(root),
                "status": (
                    "ready_to_publish"
                    if job["status"] == "retry_wait" and job["result"].get("publish_ready")
                    else "completed_with_errors"
                    if job["status"] == "succeeded" and job["result"].get("completed_with_errors")
                    else "pausing"
                    if job["result"].get("control") in ("pause", "cancel")
                    and job["status"] == "running"
                    else "paused"
                    if job["status"] == "retry_wait"
                    else job["status"]
                ),
                "graph": job["payload"].get("graph", {}),
                "pipeline": job["result"],
                "counts": dict(Counter(r["status"] for r in rows)),
                "total": len(rows),
                "error": job["last_error"],
                "created_at": job["created_at"].isoformat(),
            }
            if details:
                result["items"] = [
                    {
                        "id": str(r["id"]),
                        "line": r["payload"]["line"],
                        "entity_name": r["payload"]["record"].get("entity_name", ""),
                        "status": r["status"],
                        "stage": r["result"].get("stage"),
                        "error": r["last_error"],
                        "retryable": r["result"].get("retryable", False),
                    }
                    for r in sorted(rows, key=lambda r: r["payload"]["line"])
                ]
            return result

    def retry(self, root, ids):
        with self.engine.begin() as conn:
            parent = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.id == root, jobs.c.type == "csv_import")
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if not parent or parent["status"] != "failed":
                fail("JOB_NOT_RETRYABLE", "Lượt nhập đang chạy hoặc không tồn tại.", 409)
            rows = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.parent_id == root, jobs.c.id.in_(ids))
                    .with_for_update()
                )
                .mappings()
                .all()
            )
            if len(rows) != len(ids) or any(
                r["status"] != "failed" or not r["result"].get("retryable") for r in rows
            ):
                fail("JOB_NOT_RETRYABLE", "Có dòng không thể retry.", 409)
            conn.execute(
                jobs.update()
                .where(jobs.c.id.in_(ids))
                .values(status="pending", next_attempt_at=datetime.now(UTC))
            )
            conn.execute(jobs.update().where(jobs.c.id == root).values(status="pending"))

    def control(self, root, action):
        with self.engine.begin() as conn:
            job = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.id == root, jobs.c.type == "csv_import")
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if not job:
                fail("JOB_NOT_CONTROLLABLE", "Lượt nhập không hỗ trợ điều khiển pipeline.", 409)
            if job["result"].get("stage") == "publishing" and job["status"] == "running":
                fail("JOB_NOT_CONTROLLABLE", "Đang công bố dữ liệu, hãy đợi hoàn tất.", 409)
            state = job["status"]
            result = dict(job["result"])
            if action in ("resume", "resume_only"):
                if state not in ("retry_wait", "failed"):
                    fail("JOB_NOT_RETRYABLE", "Lượt nhập chưa tạm dừng hoặc chưa lỗi.", 409)
                if action == "resume":
                    conn.execute(
                        jobs.update()
                        .where(
                            jobs.c.parent_id == root,
                            jobs.c.status == "failed",
                            jobs.c.result["retryable"].as_boolean().is_(True),
                        )
                        .values(status="pending")
                    )
                    result.pop("publish_ready", None)
                elif result.get("publish_ready"):
                    fail("READY_TO_PUBLISH", "Dữ liệu đã sẵn sàng. Hãy bấm Công bố.", 409)
                result.pop("publish_requested", None)
                result.pop("control", None)
                result.pop("pause_reason", None)
                values = {"status": "pending", "last_error": None, "result": result}
            elif action == "publish":
                if state not in ("retry_wait", "failed") or not result.get("publish_ready"):
                    fail("NOT_READY_TO_PUBLISH", "Lượt nhập chưa sẵn sàng công bố.", 409)
                pending = conn.scalar(
                    sa.select(sa.func.count())
                    .select_from(jobs)
                    .where(jobs.c.parent_id == root, jobs.c.status == "pending")
                )
                if pending:
                    fail("NOT_READY_TO_PUBLISH", "Vẫn còn bản ghi chưa xử lý.", 409)
                result.pop("control", None)
                result.pop("pause_reason", None)
                result.update(publish_requested=True, stage="publish_queued")
                values = {"status": "pending", "last_error": None, "result": result}
            elif action in ("pause", "cancel"):
                if state not in ("pending", "running", "retry_wait", "failed"):
                    fail("JOB_NOT_CONTROLLABLE", "Lượt nhập đã kết thúc.", 409)
                result["control"] = action
                target = "cancelled" if action == "cancel" else "retry_wait"
                values = {"result": result, "status": "running" if state == "running" else target}
            else:
                fail("INVALID_ACTION", "Hành động không hợp lệ.", 422)
            conn.execute(
                jobs.update()
                .where(jobs.c.id == root)
                .values(**values, updated_at=datetime.now(UTC))
            )
