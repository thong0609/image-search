"""Record-based totals for an entire upload, independent of source file layout."""

from collections import Counter
from uuid import UUID

import sqlalchemy as sa

from image_search.adapters.postgres.schema import jobs
from image_search.auth.service import fail
from image_search.ingestion.service import Imports


def state(roots):
    statuses = {r["status"] for r in roots}
    if "running" in statuses:
        return (
            "pausing"
            if any(r["result"].get("control") for r in roots if r["status"] == "running")
            else "running"
        )
    if "pending" in statuses:
        return "pending"
    if "retry_wait" in statuses:
        return (
            "ready_to_publish"
            if all(
                r["result"].get("publish_ready") or r["status"] in ("succeeded", "cancelled")
                for r in roots
            )
            else "paused"
        )
    if any(r["result"].get("completed_with_errors") for r in roots) and statuses <= {
        "succeeded",
        "cancelled",
    }:
        return "completed_with_errors"
    if "failed" in statuses:
        return "failed"
    return "cancelled" if "cancelled" in statuses else "succeeded"


def can_publish(roots):
    return any(r["result"].get("publish_ready") for r in roots) and all(
        r["status"] in ("succeeded", "cancelled")
        or (r["status"] in ("retry_wait", "failed") and r["result"].get("publish_ready"))
        for r in roots
    )


def effective_status(roots):
    clauses = []
    for root in roots:
        graph_pending = root["payload"].get("graph", {}).get("enabled") and root["result"].get(
            "graph_status"
        ) not in ("staged", "empty")
        unchanged = sa.and_(
            jobs.c.status == "skipped", jobs.c.result["stage"].as_string() == "unchanged"
        )
        if root["status"] == "cancelled":
            unfinished = jobs.c.status.in_(["running", "pending"])
            if graph_pending:
                unfinished = sa.or_(unfinished, unchanged)
            clauses.append((sa.and_(jobs.c.parent_id == root["id"], unfinished), "cancelled"))
        elif graph_pending:
            clauses.append(
                (
                    sa.and_(jobs.c.parent_id == root["id"], unchanged),
                    "pending" if root["status"] == "pending" else "running",
                )
            )
    return sa.case(*clauses, else_=jobs.c.status) if clauses else jobs.c.status


class BatchTracking:
    def __init__(self, engine):
        self.engine = engine

    def roots(self, batch):
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.select(jobs)
                    .where(
                        jobs.c.type == "csv_import",
                        sa.or_(
                            jobs.c.id == batch, jobs.c.payload["group_id"].as_string() == str(batch)
                        ),
                    )
                    .order_by(jobs.c.created_at)
                )
                .mappings()
                .all()
            )
        if not rows:
            fail("RESOURCE_NOT_FOUND", "Không tìm thấy lượt nhập.", 404)
        return rows

    def summary(self, roots):
        ids = [r["id"] for r in roots]
        effective = effective_status(roots)
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.select(
                        jobs.c.parent_id,
                        jobs.c.status,
                        effective.label("effective"),
                        jobs.c.result["stage"].as_string().label("stage"),
                        sa.func.count().label("n"),
                    )
                    .where(jobs.c.parent_id.in_(ids), jobs.c.type == "csv_item")
                    .group_by(jobs.c.parent_id, jobs.c.status, "stage", "effective")
                )
                .mappings()
                .all()
            )
        counts = Counter()
        unchanged, prepared, excluded = 0, 0, 0
        for row in rows:
            current = row["effective"]
            counts[current] += row["n"]
            if row["status"] == "skipped" and row["stage"] != "unchanged":
                excluded += row["n"]
            if row["stage"] == "unchanged":
                unchanged += row["n"]
            if row["stage"] in ("staged", "published", "unchanged") or row["status"] == "succeeded":
                prepared += row["n"]
        total = sum(counts.values())
        processed = sum(counts[k] for k in ("succeeded", "failed", "skipped"))
        metrics = Counter()
        stages = Counter()
        messages = []
        for root in roots:
            result = root["result"]
            if root["status"] == "running":
                stages[result.get("stage", "images")] += 1
            for phase in ("extraction", "normalization"):
                value = result.get(phase, {})
                for key in (
                    "requests",
                    "api_errors",
                    "input_tokens",
                    "output_tokens",
                    "in_flight",
                    "retry_waiting",
                ):
                    metrics[key] += value.get(key, 0)
            metrics["extracted_records"] += result.get("extraction", {}).get("completed_records", 0)
            message = root["last_error"] or result.get("pause_reason")
            if message and message not in messages:
                messages.append(message)
        active = [r for r in roots if r["status"] == "running"]
        metrics["in_flight"] = sum(
            r["result"].get("extraction", {}).get("in_flight", 0)
            + r["result"].get("normalization", {}).get("in_flight", 0)
            for r in active
        )
        metrics["retry_waiting"] = sum(
            r["result"].get(phase, {}).get("retry_waiting", 0)
            for r in active
            for phase in ("extraction", "normalization")
        )
        embedding = [
            r["result"]["registry_embedding"]
            for r in roots
            if r["result"].get("registry_embedding")
        ]
        normalization = [
            r["result"]["normalization"] for r in roots if r["result"].get("normalization")
        ]
        pipeline = {}
        for root in roots:
            running = root["status"] == "running"
            for name, row in root["result"].get("pipeline", {}).items():
                target = pipeline.setdefault(name, Counter())
                for key in ("pending", "running", "completed", "failed", "failures", "seconds"):
                    target[key] += row.get(key, 0) if key != "running" or running else 0
            extraction = root["result"].get("extraction", {})
            if extraction:
                target = pipeline.setdefault("extraction", Counter())
                for key, field in {
                    "pending": "pending_records",
                    "running": "running_records",
                    "completed": "completed_records",
                    "failed": "failed_records",
                    "api_errors": "api_errors",
                    "failures": "validation_errors",
                    "request_seconds": "request_seconds",
                    "retry_waiting": "retry_waiting",
                }.items():
                    target[key] += (
                        extraction.get(field, 0)
                        if running or key not in ("running", "retry_waiting")
                        else 0
                    )
            normalized = root["result"].get("normalization", {})
            if normalized:
                target = pipeline.setdefault("normalization", Counter())
                target["retry_waiting"] += normalized.get("retry_waiting", 0) if running else 0
                target["request_seconds"] += normalized.get("request_seconds", 0)
                target["api_errors"] += normalized.get("api_errors", 0)
        return {
            "pipeline": {name: dict(row) for name, row in pipeline.items()},
            "registry_embedding": {
                "completed": sum(r.get("completed", 0) for r in embedding),
                "total": sum(r.get("total", 0) for r in embedding),
                "updated_at": max((r.get("updated_at", "") for r in embedding), default=""),
            }
            if embedding
            else None,
            "normalization_progress": {
                "completed": sum(r.get("completed", 0) for r in normalization),
                "requests": sum(r.get("requests", 0) for r in normalization),
                "exact_matches": sum(r.get("exact_matches", 0) for r in normalization),
                "embedded": sum(r.get("embedded", 0) for r in normalization),
                "semantic_decisions": sum(r.get("semantic_decisions", 0) for r in normalization),
            }
            if normalization
            else None,
            "updated_at": max(r["updated_at"] for r in roots).isoformat(),
            "current_stage": next(
                (r["result"].get("stage") for r in reversed(roots) if r["status"] == "running"),
                roots[-1]["result"].get("stage"),
            ),
            "batch_id": roots[0]["payload"].get("group_id", str(roots[0]["id"])),
            "status": state(roots),
            "total": total,
            "processed": processed,
            "counts": {
                k: counts[k]
                for k in ("succeeded", "failed", "skipped", "pending", "running", "cancelled")
            },
            "unchanged": unchanged,
            "prepared": prepared,
            "work_total": total - excluded,
            "published": counts["succeeded"],
            "graph_enabled": any(r["payload"].get("graph", {}).get("enabled") for r in roots),
            "metrics": dict(metrics),
            "stages": dict(stages),
            "messages": messages,
            "file_count": len(roots),
            "created_at": roots[0]["created_at"].isoformat(),
            "can_pause": any(
                r["status"] in ("pending", "running") and r["result"].get("stage") != "publishing"
                for r in roots
            ),
            "can_publish": can_publish(roots),
            "can_resume": any(
                r["status"] in ("retry_wait", "failed") and not r["result"].get("publish_ready")
                for r in roots
            ),
            "can_retry": any(r["status"] in ("retry_wait", "failed") for r in roots),
            "can_cancel": any(
                r["status"] in ("pending", "running", "retry_wait", "failed")
                and r["result"].get("stage") != "publishing"
                for r in roots
            ),
        }

    def recent(self):
        with self.engine.connect() as conn:
            roots = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.type == "csv_import")
                    .order_by(jobs.c.created_at.desc())
                    .limit(300)
                )
                .mappings()
                .all()
            )
        groups = list(dict.fromkeys(r["payload"].get("group_id", str(r["id"])) for r in roots))[:20]
        return [self.summary(self.roots(UUID(g))) for g in groups]

    def report(self, batch, status="failed", offset=0):
        roots = self.roots(batch)
        ids = [r["id"] for r in roots]
        condition = [jobs.c.parent_id.in_(ids), jobs.c.type == "csv_item"]
        effective = effective_status(roots)
        if status != "all":
            condition.append(effective == status)
        with self.engine.connect() as conn:
            count = conn.scalar(sa.select(sa.func.count()).select_from(jobs).where(*condition))
            rows = (
                conn.execute(
                    sa.select(jobs, effective.label("effective"))
                    .where(*condition)
                    .order_by(jobs.c.created_at, jobs.c.id)
                    .offset(offset)
                    .limit(50)
                )
                .mappings()
                .all()
            )
        return {
            **self.summary(roots),
            "item_total": count,
            "offset": offset,
            "items": [
                {
                    "id": str(r["id"]),
                    "import_id": str(r["parent_id"]),
                    "line": r["payload"]["line"],
                    "entity_name": r["payload"]["record"].get("entity_name", ""),
                    "status": r["effective"],
                    "error": r["last_error"],
                    "stage": r["result"].get("stage"),
                }
                for r in rows
            ],
            "import_ids": [str(r["id"]) for r in roots],
        }

    def control(self, batch, action):
        roots = self.roots(batch)
        if action == "publish" and not can_publish(roots):
            fail("NOT_READY_TO_PUBLISH", "Lượt nhập chưa sẵn sàng công bố.", 409)
        service = Imports(self.engine)
        applied = 0
        for root in roots:
            if action == "resume_only" and root["result"].get("publish_ready"):
                continue
            if action == "publish" and not root["result"].get("publish_ready"):
                continue
            allowed = (
                ("retry_wait", "failed")
                if action in ("resume", "resume_only", "publish")
                else ("pending", "running", "retry_wait", "failed")
            )
            if root["status"] in allowed and not (
                root["status"] == "running" and root["result"].get("stage") == "publishing"
            ):
                service.control(root["id"], action)
                applied += 1
        return {"applied": applied, "status": self.summary(self.roots(batch))["status"]}
