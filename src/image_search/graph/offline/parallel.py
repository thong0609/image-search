"""Bounded parallel extraction, global circuit breaker and live tracking."""

import html
import json
import queue
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import httpx

from image_search.files import read_json
from image_search.graph.offline import hybrid
from image_search.graph.offline.extract import atomic_json, prepare
from image_search.graph.offline.models import Extraction, digest, output_schema
from image_search.graph.offline.modes import (
    MODES,
    RULES_VERSION,
    RuleExtractor,
    hybrid_output,
    hybrid_request,
    rule_output,
)


def prepare_files(paths, max_chars=9000, max_records=8):
    """Namespace CSV row IDs across files; preserve the original row ID for audit."""
    names = [Path(p).name for p in paths]
    if len(names) != len(set(names)):
        raise ValueError("Tên file nguồn trùng")
    queues = []
    for path in paths:
        groups = []
        for group in prepare(path, max_chars):
            for start in range(0, len(group["records"]), max_records):
                rows = []
                for row in group["records"][start : start + max_records]:
                    rows.append(
                        {
                            **row,
                            "source_record_id": row["record_id"],
                            "record_id": f"{Path(path).name}:{row['record_id']}",
                        }
                    )
                groups.append({**group, "source_file": Path(path).name, "records": rows})
        queues.append(groups)
    # Interleave files so tracking and pilot feedback cover every selected file early.
    return [queue[i] for i in range(max(map(len, queues))) for queue in queues if i < len(queue)]


class Tracker:
    def __init__(self, groups, output, workers, max_requests, error_limit=10, on_progress=None):
        self.should_stop = None
        self.on_progress = on_progress
        self.output = Path(output)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.started = time.monotonic()
        previous = (
            read_json(self.output / "progress.json")
            if (self.output / "progress.json").exists()
            else {}
        )
        self.previous_elapsed = previous.get("elapsed_seconds", 0)
        self.run_requests = 0
        self.request_batches = {}
        self.batches = {}
        self.accounted = {}
        self.completed_this_run = 0
        self.data = {
            "state": "running",
            "workers": workers,
            "max_requests": max_requests,
            "error_limit": error_limit,
            "consecutive_api_errors": 0,
            "requests": 0,
            "api_errors": 0,
            "validation_errors": 0,
            "completed_batches": 0,
            "completed_records": 0,
            "cached_batches": 0,
            "failed_batches": 0,
            "in_flight": 0,
            "retry_waiting": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "cost_usd": None,
            "triples": 0,
            "total_batches": 0,
            "total_records": 0,
            "files": {},
            "pause_reason": None,
        }
        for key in (
            "requests",
            "api_errors",
            "validation_errors",
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "request_seconds",
        ):
            self.data[key] = previous.get(key, 0)
        for path in (self.output / "batch-progress").glob("*.json"):
            row = read_json(path)
            row.update(running=False, retrying=False)
            self.batches[path.stem] = row
            self.sync_batch(path.stem)
        if not self.batches:
            # Upgrade older runs from successful extraction checkpoints, without API calls.
            for path in (self.output / "responses").glob("*.json"):
                saved = read_json(path)
                group = saved["input"]
                self.register(group)
                self.batches[digest(group)].update(
                    status="completed",
                    triples=sum(len(r["triples"]) for r in saved["output"]["records"]),
                )
                self.sync_batch(digest(group))
        for group in groups:
            self.register(group)
        self.event("started")

    def register(self, group):
        self.batches.setdefault(
            digest(group),
            {
                "source": group.get("source_file", "input"),
                "records": len(group["records"]),
                "status": "pending",
                "triples": 0,
            },
        )
        self.sync_batch(digest(group))

    def sync_batch(self, key):
        row = self.batches[key]
        for value, sign in ((self.accounted.get(key), -1), (row, 1)):
            if value is None:
                continue
            counts = {
                "total_batches": 1,
                "total_records": value["records"],
                "completed_batches": int(value["status"] == "completed"),
                "completed_records": value["records"] if value["status"] == "completed" else 0,
                "failed_batches": int(value["status"] == "failed"),
                "failed_records": value["records"] if value["status"] == "failed" else 0,
                "triples": value["triples"],
                "running_records": value["records"] if value.get("running") else 0,
                "retry_records": value["records"] if value.get("retrying") else 0,
                "pending_records": value["records"]
                if value["status"] == "pending"
                and not value.get("running")
                and not value.get("retrying")
                else 0,
            }
            file = self.data["files"].setdefault(value["source"], {})
            for name, count in counts.items():
                self.data[name] = self.data.get(name, 0) + sign * count
                file[name] = file.get(name, 0) + sign * count
        self.accounted[key] = dict(row)
        atomic_json(self.output / "batch-progress" / f"{key}.json", row)

    def failed(self, group):
        with self.lock:
            self.batches[digest(group)]["status"] = "failed"
            self.sync_batch(digest(group))
            self.event("batch_error", batch=digest(group))

    def event(self, event, **fields):
        with self.lock:
            self.data["elapsed_seconds"] = round(
                self.previous_elapsed + time.monotonic() - self.started, 2
            )
            self.data["updated_at"] = datetime.now(UTC).isoformat()
            new = self.completed_this_run
            elapsed = time.monotonic() - self.started
            self.data["batches_per_minute"] = round(new * 60 / elapsed, 2) if elapsed else 0
            self.data["estimated_remaining_seconds"] = (
                round((self.data["total_batches"] - self.data["completed_batches"]) * elapsed / new)
                if new and self.data["state"] == "running"
                else None
            )
            row = {"event": event, "at": self.data["updated_at"], **fields}
            self.output.mkdir(parents=True, exist_ok=True)
            with (self.output / "events.jsonl").open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            atomic_json(self.output / "progress.json", self.data)
            summary = json.dumps(self.data, ensure_ascii=False, indent=2)
            page = '<meta charset="utf-8"><meta http-equiv="refresh" content="5">'
            page += "<title>Offline graph tracking</title><h1>Offline graph tracking</h1>"
            page += "<p>Tự cập nhật 5 giây. Token bao gồm output lỗi nếu API có trả usage.</p>"
            page += "<pre>" + html.escape(summary) + "</pre>"
            temporary = self.output / "tracking.tmp"
            temporary.write_text(page)
            temporary.replace(self.output / "tracking.html")
            if self.on_progress:
                self.on_progress(json.loads(json.dumps(self.data)))
            print(json.dumps(row, ensure_ascii=False), flush=True)

    def pause(self, reason):
        with self.lock:
            if not self.stop.is_set():
                self.data.update(
                    state="pausing",
                    pause_reason=reason,
                    errors_at_pause=self.data["consecutive_api_errors"],
                )
                self.stop.set()
                self.event("pausing", reason=reason)

    def reserve(self, key, group=None):
        with self.lock:
            if self.should_stop and self.should_stop():
                self.pause("admin_control")
            if (self.output / "PAUSE").exists():
                self.pause("manual_pause_file")
            if self.stop.is_set():
                return False
            if (
                self.data["max_requests"] is not None
                and self.run_requests >= self.data["max_requests"]
            ):
                self.pause("request_budget_reached")
                return False
            if group is not None:
                batch_key = digest(group)
                self.request_batches[key] = batch_key
                self.batches[batch_key]["running"] = True
                self.sync_batch(batch_key)
            self.run_requests += 1
            self.data["requests"] += 1
            self.data["in_flight"] += 1
            self.event("request_started", batch=key)
            return True

    def api_result(self, key, status=None, usage=None, error=None, seconds=0):
        with self.lock:
            self.data["in_flight"] -= 1
            self.data["request_seconds"] += seconds
            if key in self.request_batches:
                self.batches[self.request_batches[key]]["running"] = False
                self.sync_batch(self.request_batches[key])
            if error or status != 200:
                self.data["api_errors"] += 1
                self.data["consecutive_api_errors"] += 1
                if self.data["consecutive_api_errors"] >= self.data["error_limit"]:
                    self.pause("consecutive_api_errors")
            else:
                self.data["consecutive_api_errors"] = 0
            usage = usage or {}
            self.data["input_tokens"] += usage.get("prompt_tokens", 0)
            self.data["output_tokens"] += usage.get("completion_tokens", 0)
            self.data["reasoning_tokens"] += (usage.get("completion_tokens_details") or {}).get(
                "reasoning_tokens", 0
            )
            self.event("api_result", batch=key, status=status, error=error)

    def complete(self, group, saved, cached=False):
        with self.lock:
            self.register(group)
            self.batches[digest(group)].update(
                status="completed",
                triples=sum(len(r["triples"]) for r in saved["output"]["records"]),
            )
            self.sync_batch(digest(group))
            self.completed_this_run += int(not cached)
            self.data["cached_batches"] += int(cached)
            self.event("batch_completed", source=group.get("source_file"), cached=cached)


def run_parallel(
    groups,
    output,
    settings,
    max_requests=None,
    workers=16,
    error_limit=10,
    attempts=10,
    backoff=2,
    on_progress=None,
    should_stop=None,
    stream=None,
    on_batch=None,
    mode="llm",
    extractor=None,
):
    if not 1 <= workers <= 64 or (max_requests is not None and max_requests < 1) or backoff <= 0:
        raise ValueError("workers 1..64, max_requests >=1, backoff >0")
    if mode not in MODES:
        raise ValueError("Chế độ trích xuất không hợp lệ")
    if mode != "rules":
        settings.validate_endpoint()
        settings.require_key()
    output = Path(output)
    prompt = Path(__file__).with_name("prompt.txt").read_text()
    # The llm config is unchanged so existing checkpoints and paused jobs stay valid.
    config = {
        "model": settings.model,
        "base_url": settings.base_url,
        "prompt": prompt,
        "schema": output_schema(),
        "max_tokens": settings.max_tokens,
        "request_options": settings.request_options(),
    }
    if mode == "hybrid":
        prompt = hybrid.PROMPT
        config = {
            **config,
            "mode": "hybrid",
            "prompt": prompt,
            "schema": hybrid.output_schema(),
            "rules": RULES_VERSION,
        }
    elif mode == "rules":
        config = {"mode": "rules", "rules": RULES_VERSION}
    if mode != "llm":
        extractor = extractor or RuleExtractor()
    manifest = {
        "groups_sha256": digest(groups) if stream is None else "stream-v1",
        "config": config,
    }
    if (output / "run.json").exists() and read_json(output / "run.json") != manifest:
        raise ValueError("Thư mục run có input/cấu hình khác; dùng thư mục mới")
    atomic_json(output / "run.json", manifest)
    keys = [digest({"config": config, "input": g}) for g in groups]
    if len(keys) != len(set(keys)):
        raise ValueError("Batch input trùng")
    tracker = Tracker(groups, output, workers, max_requests, error_limit, on_progress)
    tracker.should_stop = should_stop
    results = {}
    pending_groups = []
    for group, key in zip(groups, keys, strict=True):
        path = output / "responses" / f"{key}.json"
        if path.exists():
            saved = read_json(path)
            if saved["input"] != group or saved["config"] != config:
                raise ValueError("Checkpoint không khớp")
            Extraction.model_validate(saved["output"]).check_input(group)
            results[key] = saved
            tracker.complete(group, saved, cached=True)
            if on_batch:
                on_batch(saved)
        else:
            pending_groups.append((group, key))

    with (
        nullcontext()
        if mode == "rules"
        else httpx.Client(
            base_url=settings.base_url.rstrip("/") + "/",
            headers={"Authorization": "Bearer " + settings.api_key.get_secret_value()},
            timeout=settings.timeout,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=workers, max_keepalive_connections=workers),
        )
    ) as client:

        def process(pair):
            group, key = pair
            if mode == "rules":
                # Local extraction: no request, no budget, same checkpoint contract.
                started = time.monotonic()
                extracted, types = rule_output(group, extractor)
                saved = {
                    "input": group,
                    "config": config,
                    "output": extracted,
                    "types": types,
                    "usage": {},
                    "seconds": time.monotonic() - started,
                }
                atomic_json(output / "responses" / f"{key}.json", saved)
                tracker.complete(group, saved)
                return saved
            user_input, base, base_types = (
                hybrid_request(group, extractor) if mode == "hybrid" else (group, None, None)
            )
            body = {
                "model": settings.model,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(user_input, ensure_ascii=False)},
                ],
                **settings.request_options(),
                "stream": False,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "MissingFacts" if mode == "hybrid" else "RecordTriples",
                        "strict": True,
                        "schema": config["schema"],
                    },
                },
            }
            validation_errors = 0
            for attempt in range(attempts):
                if not tracker.reserve(key, group):
                    return None
                started = time.monotonic()
                log = {"input": group, "request": body, "attempt": attempt + 1}
                retry_after = 0
                try:
                    response = client.post("chat/completions", json=body)
                except httpx.HTTPError as error:
                    log.update(error_type=type(error).__name__, seconds=time.monotonic() - started)
                    tracker.api_result(key, error=type(error).__name__, seconds=log["seconds"])
                else:
                    log.update(status=response.status_code, seconds=time.monotonic() - started)
                    try:
                        raw = response.json()
                    except ValueError:
                        raw = {}
                    log["raw_response"] = raw
                    tracker.api_result(
                        key,
                        status=response.status_code,
                        seconds=log["seconds"],
                        usage=raw.get("usage") if isinstance(raw, dict) else None,
                    )
                    if response.status_code == 200:
                        try:
                            choice = raw["choices"][0]
                            if choice["finish_reason"] != "stop":
                                raise ValueError("unfinished_output")
                            content = choice["message"]["content"]
                            extra = {}
                            if mode == "hybrid":
                                extracted, types, dropped = hybrid_output(
                                    content, group, base, base_types
                                )
                                extra = {"types": types, "dropped_ungrounded": dropped}
                            else:
                                parsed = Extraction.model_validate_json(content)
                                extracted = parsed.check_input(group).model_dump()
                            saved = {
                                "input": group,
                                "config": config,
                                "output": extracted,
                                **extra,
                                "usage": raw.get("usage", {}),
                                "seconds": log["seconds"],
                            }
                            atomic_json(output / "attempts" / f"{key}-{time.time_ns()}.json", log)
                            atomic_json(output / "responses" / f"{key}.json", saved)
                            tracker.complete(group, saved)
                            return saved
                        except (ValueError, KeyError, TypeError, IndexError) as error:
                            validation_errors += 1
                            log.update(validation_error=type(error).__name__)
                            with tracker.lock:
                                tracker.data["validation_errors"] += 1
                            if validation_errors >= 3:
                                tracker.pause("repeated_invalid_output")
                    try:
                        retry_after = float(response.headers.get("Retry-After", "0"))
                    except ValueError:
                        pass
                atomic_json(output / "attempts" / f"{key}-{time.time_ns()}.json", log)
                tracker.failed(group)
                if tracker.stop.is_set():
                    return None
                if attempt + 1 == attempts:
                    tracker.pause("batch_retry_limit")
                    return None
                delay = max(backoff * 2**attempt, retry_after)
                with tracker.lock:
                    tracker.batches[digest(group)]["retrying"] = True
                    tracker.sync_batch(digest(group))
                    tracker.data["retry_waiting"] += 1
                    tracker.event("retry_wait", batch=key, seconds=delay, next_attempt=attempt + 2)
                interrupted = tracker.stop.wait(delay)
                with tracker.lock:
                    tracker.batches[digest(group)]["retrying"] = False
                    tracker.sync_batch(digest(group))
                    tracker.data["retry_waiting"] -= 1
                    tracker.event("retry_wait_finished", batch=key)
                if interrupted:
                    return None
            return None

        iterator = iter(pending_groups)
        source_finished = stream is None
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {}

            def submit_pair(pair):
                pending[pool.submit(process, pair)] = pair[1]

            def next_pair():
                nonlocal source_finished
                if stream is None:
                    return next(iterator, None)
                try:
                    group = stream.get_nowait()
                except queue.Empty:
                    return None
                if group is None:
                    source_finished = True
                    return None
                key = digest({"config": config, "input": group})
                if key in keys:
                    raise ValueError("Batch stream trùng")
                keys.append(key)
                with tracker.lock:
                    tracker.register(group)
                    tracker.event("batch_ready", batch=key)
                path = output / "responses" / f"{key}.json"
                if path.exists():
                    saved = read_json(path)
                    if saved["input"] != group or saved["config"] != config:
                        raise ValueError("Checkpoint stream không khớp")
                    Extraction.model_validate(saved["output"]).check_input(group)
                    results[key] = saved
                    tracker.complete(group, saved, cached=True)
                    if on_batch:
                        try:
                            on_batch(saved)
                        except BaseException:
                            tracker.pause("normalization_failed")
                            raise
                    return (None, None)
                return group, key

            while pending or not source_finished or stream is None:
                if should_stop and should_stop():
                    tracker.pause("admin_control")
                if (output / "PAUSE").exists():
                    tracker.pause("manual_pause_file")
                while len(pending) < workers and not tracker.stop.is_set():
                    pair = next_pair()
                    if pair is None:
                        break
                    if pair[0] is not None:
                        submit_pair(pair)
                if not pending:
                    if tracker.stop.is_set() or source_finished:
                        break
                    time.sleep(0.1)
                    continue
                finished, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in finished:
                    key = pending.pop(future)
                    try:
                        saved = future.result()
                    except Exception:
                        tracker.pause("unexpected_worker_error")
                        raise
                    if saved is not None:
                        results[key] = saved
                        if on_batch:
                            try:
                                on_batch(saved)
                            except BaseException:
                                tracker.pause("normalization_failed")
                                raise
                if tracker.stop.is_set() and not pending:
                    break
    complete = len(results) == len(keys) and not tracker.stop.is_set()
    tracker.data["state"] = "completed" if complete else "paused"
    tracker.event("run_finished", complete=complete)
    atomic_json(output / "usage.json", tracker.data)
    if complete:
        atomic_json(output / "extractions.json", [results[key] for key in keys])
    return tracker.data
