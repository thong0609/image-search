"""Bridge durable import jobs to the same offline functions used by the CLI."""

from collections import defaultdict
from datetime import UTC, datetime

import sqlalchemy as sa

from image_search.adapters.postgres.schema import jobs
from image_search.files import read_json
from image_search.graph.offline.extract import Settings, atomic_json
from image_search.graph.offline.modes import graph_mode
from image_search.graph.offline.parallel import run_parallel
from image_search.ingestion.stages import StageProgress, StageQueue


class PipelinePaused(Exception):
    pass


class OfflineImport:
    def __init__(self, engine, settings, root):
        self.engine, self.settings, self.root = engine, settings, root
        self.folder = settings.storage_root / "imports" / str(root["id"]) / "offline"

    def control(self):
        with self.engine.connect() as conn:
            result = conn.scalar(sa.select(jobs.c.result).where(jobs.c.id == self.root["id"]))
        return (result or {}).get("control")

    def progress(self, stage, progress=None, **extra):
        with self.engine.begin() as conn:
            row = (
                conn.execute(sa.select(jobs).where(jobs.c.id == self.root["id"]).with_for_update())
                .mappings()
                .one()
            )
            if extra.get("registry_embedding") is not None:
                extra["registry_embedding"] = {
                    **extra["registry_embedding"],
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            result = {**row["result"], "stage": stage, **extra}
            if progress is not None:
                result[stage] = progress
            conn.execute(
                jobs.update()
                .where(jobs.c.id == self.root["id"])
                .values(result=result, updated_at=sa.func.now())
            )
        if self.control():
            raise PipelinePaused("admin_control")

    def check(self):
        if self.control():
            raise PipelinePaused("admin_control")

    def run(self, records, responses=None):
        """Finalize supplied extraction against the published/shared canonical catalog."""
        from image_search.ingestion.normalization import NormalizationSession

        if responses is None:
            path = self.folder / "stream-extract" / "extractions.json"
            if not path.exists():
                path = self.folder / "extract" / "extractions.json"
            responses = read_json(path)
        session = NormalizationSession(self)
        try:
            for response in responses:
                session.process(response)
            return session.finish(records)
        finally:
            session.close()


class ImageGraphStream:
    """One bounded graph consumer overlaps image preparation; checkpoints survive restart."""

    def __init__(self, offline, records=(), progress=None):
        import queue
        from threading import Event, Thread

        self.offline = offline
        self.queue = queue.Queue(maxsize=32)
        self.stop = Event()
        self.done = Event()
        self.error = None
        self.normalization = None
        self.normalization_queue = None
        self.staging_queue = None
        self.stages = progress or StageProgress(offline)
        # Migrate batch-count tracking to stable record IDs; retain historical failures.
        for stage in ("normalization", "staging"):
            for key, row in list(self.stages.rows.get(stage, {}).items()):
                if not key.startswith("record:"):
                    self.stages.update(stage, key, row["status"], 0)
        self.progress = None
        self.records = {}
        self.assigned = set()
        self.groups_path = offline.folder / "stream-groups.json"
        saved = read_json(self.groups_path) if self.groups_path.exists() else []
        ready = {r["record_id"]: r for r in records}
        self.records.update(ready)
        # Do not replay metadata whose image checkpoint no longer exists.
        # Keep original batch boundaries for cache lookup; normalize only eligible records.
        self.groups = [g for g in saved if any(r["record_id"] in ready for r in g["records"])]
        self.saved_groups = list(self.groups)
        for group in self.groups:
            self.assigned.update(r["record_id"] for r in group["records"])

        self.extracted_ids = set()
        for path in (offline.folder / "stream-extract" / "responses").glob("*.json"):
            saved_response = read_json(path)
            self.extracted_ids.update(r["record_id"] for r in saved_response["input"]["records"])

        def tracking(value):
            value = {
                **value,
                "historical_completed_records": value.get("completed_records", 0),
                "historical_total_records": value.get("total_records", 0),
                "completed_records": len(self.extracted_ids.intersection(self.records)),
                "total_records": len(self.records),
            }
            self.progress = value
            try:
                offline.progress("images_graph", value, extraction=value)
            except PipelinePaused:
                self.stop.set()

        def consume():
            try:
                from image_search.ingestion.normalization import NormalizationSession

                self.normalization = NormalizationSession(offline)
                if hasattr(self.normalization, "resolver"):
                    self.normalization.resolver.should_stop = lambda: (
                        self.stop.is_set() or offline.control()
                    )
                self.staging_queue = StageQueue(
                    "staging", self.normalization.stage, self.stages, self.check_control
                )
                self.normalization.on_normalized = lambda artifact: self.staging_queue.put(
                    ["record:" + str(r["record_id"]) for r in artifact["sources"]],
                    artifact,
                    len(artifact["sources"]),
                )
                self.normalization_queue = StageQueue(
                    "normalization", self.normalize_batch, self.stages, self.check_control
                )
                self.progress = run_parallel(
                    [],
                    offline.folder / "stream-extract",
                    Settings(max_tokens=8192),
                    None,
                    mode=graph_mode(offline.root),
                    workers=offline.root["payload"]["graph"]["workers"],
                    stream=self.queue,
                    on_progress=tracking,
                    should_stop=lambda: self.stop.is_set() or offline.control(),
                    on_batch=self.enqueue_normalization,
                )
                # Drain downstream queues after extraction; each starts on its first batch.
                if self.progress["state"] == "completed":
                    try:
                        self.normalization_queue.finish()
                    finally:
                        self.staging_queue.finish()
            except Exception as error:
                self.error = error
            finally:
                self.done.set()

        self.thread = Thread(target=consume, name="image-graph-stream")
        self.thread.start()
        try:
            for group in self.saved_groups:
                self.put(group)
            self.submit(records)
        except BaseException:
            self.close()
            raise

    def check_control(self):
        self.offline.check()
        if self.stop.is_set():
            raise PipelinePaused("admin_control")

    def eligible_response(self, response):
        eligible = set(self.records)
        return {
            **response,
            "input": {
                **response["input"],
                "records": [r for r in response["input"]["records"] if r["record_id"] in eligible],
            },
            "output": {
                **response["output"],
                "records": [r for r in response["output"]["records"] if r["record_id"] in eligible],
            },
        }

    def enqueue_normalization(self, response):
        if hasattr(self, "extracted_ids"):
            self.extracted_ids.update(r["record_id"] for r in response["input"]["records"])
        filtered = self.eligible_response(response)
        if filtered["input"]["records"]:
            self.normalization_queue.put(
                ["record:" + str(r["record_id"]) for r in filtered["input"]["records"]],
                filtered,
                len(filtered["input"]["records"]),
            )

    def normalize_batch(self, response):
        filtered = self.eligible_response(response)
        if filtered["input"]["records"]:
            self.normalization.process(filtered)

    def check(self):
        self.offline.check()
        for stage in (self.normalization_queue, self.staging_queue):
            if stage is not None:
                stage.check_health()
        if self.error:
            if str(self.error) in ("consecutive_api_errors", "batch_retry_limit", "admin_control"):
                raise PipelinePaused(str(self.error)) from self.error
            raise self.error
        if self.done.is_set() and self.progress and self.progress["state"] != "completed":
            raise PipelinePaused(self.progress.get("pause_reason") or "graph_stream_paused")

    def put(self, value):
        import queue

        while True:
            self.check()
            try:
                self.queue.put(value, timeout=0.2)
                return
            except queue.Full:
                pass

    def submit(self, records):
        self.check()
        grouped = defaultdict(list)
        for row in records:
            self.records[row["record_id"]] = row
            if row["record_id"] not in self.assigned:
                grouped[row["entity_id"]].append(row)
        for eid, rows in grouped.items():
            for start in range(0, len(rows), 8):
                part = rows[start : start + 8]
                group = {
                    "entity_id": eid,
                    "source_file": self.offline.root["payload"]["graph"].get(
                        "filename", "upload.csv"
                    ),
                    "records": [
                        {
                            k: r.get(k, "")
                            for k in (
                                "record_id",
                                "entity_name",
                                "leaf_label",
                                "page_title",
                                "image_id",
                            )
                        }
                        | {"caption": r.get("mo_ta", "")}
                        for r in part
                    ],
                }
                self.groups.append(group)
                # Persist batch boundaries before scheduling to ensure stable request hashes.
                atomic_json(self.groups_path, self.groups)
                self.assigned.update(r["record_id"] for r in part)
                self.put(group)

    def finish(self):
        self.put(None)
        while not self.done.wait(0.2):
            if self.offline.control():
                self.stop.set()
        self.check()
        if self.normalization is None:
            raise ValueError("Canonical session chưa được khởi tạo")
        return self.normalization.finish(list(self.records.values()))

    def close(self):
        self.stop.set()
        self.thread.join()
        for stage in (self.normalization_queue, self.staging_queue):
            if stage is not None:
                stage.close()
        if self.normalization is not None:
            self.normalization.close()
