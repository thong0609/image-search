"""Bounded stage queues with durable per-batch progress and one owner per resource."""

import queue
import threading
import time
from datetime import UTC, datetime

from image_search.files import read_json
from image_search.graph.offline.extract import atomic_json


class StageProgress:
    def __init__(self, offline):
        self.offline = offline
        self.folder = offline.folder / "stages"
        self.lock = threading.RLock()
        self.rows = {}
        self.summary = {}
        for path in self.folder.glob("*/*.json"):
            row = read_json(path)
            if row["status"] == "running":
                row["status"] = "pending"
            self.rows.setdefault(path.parent.name, {})[row["key"]] = row
            self.add(path.parent.name, row, 1)

    def add(self, stage, row, sign):
        from collections import Counter

        summary = self.summary.setdefault(stage, Counter())
        if row["status"] != "failed":
            summary[row["status"]] += sign * row["records"]
        summary["failed"] += (
            sign * row["records"] * bool(row.get("unresolved_error", row["status"] == "failed"))
        )
        summary["failures"] += sign * row["failures"]
        summary["seconds"] += sign * row["seconds"]

    def update(self, stage, key, status, records=0, seconds=0, error=None):
        from image_search.graph.offline.models import digest

        if isinstance(key, list):
            for item in key:
                self.update(stage, item, status, 1, seconds / len(key), error)
            return
        with self.lock:
            row = self.rows.setdefault(stage, {}).get(key)
            if row is not None:
                self.add(stage, row, -1)
            else:
                row = {"key": key, "seconds": 0, "failures": 0, "attempts": 0}
                self.rows[stage][key] = row
            # Cached work is rechecked on resume; it does not become unfinished work.
            cached = row.get("status") == "completed" and status in ("pending", "running")
            row.update(status="completed" if cached else status, records=records)
            row["seconds"] += seconds
            if status == "running" and not cached:
                row["attempts"] += 1
            if error is not None:
                row["unresolved_error"] = True
                row["failures"] += 1
                row["last_error"] = type(error).__name__
                row.setdefault("errors", []).append(
                    {"type": type(error).__name__, "at": datetime.now(UTC).isoformat()}
                )
            elif status == "completed":
                row["unresolved_error"] = False
            # One small checkpoint per batch, never rewrite every batch on each update.
            atomic_json(self.folder / stage / f"{digest(key)}.json", row)
            self.add(stage, row, 1)
            summary = {
                name: {**dict(values), "seconds": round(values["seconds"], 3)}
                for name, values in self.summary.items()
            }
            from image_search.ingestion.offline import PipelinePaused

            try:
                self.offline.progress("images_graph", pipeline=summary)
            except PipelinePaused:
                pass


class StageQueue:
    """One writer, bounded buffering; ordinary batch errors don't discard later batches."""

    def __init__(self, name, process, progress, check, capacity=32):
        self.name, self.process, self.progress, self.check = name, process, progress, check
        self.queue = queue.Queue(maxsize=capacity)
        self.stop = threading.Event()
        self.done = threading.Event()
        self.errors = []
        self.fatal = None
        self.thread = threading.Thread(target=self.consume, name=f"import-{name}")
        self.thread.start()

    def consume(self):
        from image_search.ingestion.offline import PipelinePaused

        try:
            while not self.stop.is_set():
                try:
                    entry = self.queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if entry is None:
                    break
                key, value, records = entry
                started = time.monotonic()
                try:
                    self.check()
                    self.progress.update(self.name, key, "running", records)
                    self.process(value)
                except Exception as error:
                    paused = isinstance(error, PipelinePaused) or str(error) in (
                        "consecutive_api_errors",
                        "batch_retry_limit",
                        "admin_control",
                    )
                    self.progress.update(
                        self.name,
                        key,
                        "pending" if paused else "failed",
                        records,
                        time.monotonic() - started,
                        None if paused else error,
                    )
                    if paused:
                        raise PipelinePaused(str(error)) from error
                    self.errors.append(error)
                else:
                    self.progress.update(
                        self.name, key, "completed", records, time.monotonic() - started
                    )
        except BaseException as error:
            self.fatal = error
        finally:
            self.done.set()

    def check_health(self):
        if self.fatal:
            raise self.fatal
        if self.stop.is_set():
            from image_search.ingestion.offline import PipelinePaused

            raise PipelinePaused("admin_control")

    def put(self, key, value, records):
        self.progress.update(self.name, key, "pending", records)
        self.enqueue((key, value, records))

    def enqueue(self, entry):
        while True:
            self.check()
            self.check_health()
            try:
                self.queue.put(entry, timeout=0.1)
                return
            except queue.Full:
                pass

    def finish(self):
        self.enqueue(None)
        while not self.done.wait(0.1):
            self.check()
        self.check_health()
        if self.errors:
            raise self.errors[0]

    def close(self):
        self.stop.set()
        self.thread.join()
