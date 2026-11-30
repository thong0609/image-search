"""Exact catalog match first; embed only unresolved mentions, then ask about DB top-K."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, RLock

import httpx

from image_search.files import read_json
from image_search.graph.offline.catalog import remap, vector_text
from image_search.graph.offline.extract import atomic_json
from image_search.graph.offline.models import digest
from image_search.graph.offline.modes import CLOSED_RELATIONS
from image_search.graph.offline.resolve import PROMPT, Decision


class IncrementalNormalizer:
    def __init__(
        self,
        catalog,
        settings,
        output,
        should_stop=None,
        on_progress=None,
        transport=None,
        max_requests=None,
        workers=1,
        semantic=True,
    ):
        self.catalog, self.settings, self.output = catalog, settings, Path(output)
        self.should_stop, self.on_progress = should_stop, on_progress
        self.max_requests = max_requests
        self.run_requests = 0
        self.workers = workers
        self.lock = RLock()
        self.stopped = Event()
        self.ledger_path = self.output / "mapping.json"
        self.ledger_dirty = False
        self.mapping = (
            read_json(self.ledger_path)
            if self.ledger_path.exists()
            else {"entities": {}, "relations": {}}
        )
        self.stats = (
            read_json(self.output / "progress.json")
            if (self.output / "progress.json").exists()
            else {
                "completed": 0,
                "requests": 0,
                "api_errors": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "exact_matches": 0,
                "embedded": 0,
                "semantic_decisions": 0,
                "retry_seconds": 0,
            }
        )
        self.stats["consecutive_api_errors"] = 0
        self.stats["in_flight"] = 0
        self.stats["retry_waiting"] = 0
        self.stats["retry_seconds"] = 0
        self.stats.setdefault("request_seconds", 0)
        # semantic=False (rules mode): exact catalog matches only, no LLM decisions.
        # Nothing reads the registry back within a batch then, so writes are batched.
        self.semantic = semantic
        if not semantic and hasattr(catalog, "buffer"):
            catalog.buffer = {}
        self.client = None
        if semantic:
            settings.validate_endpoint()
            settings.require_key()
            self.client = httpx.Client(
                base_url=settings.base_url.rstrip("/") + "/",
                headers={"Authorization": "Bearer " + settings.api_key.get_secret_value()},
                timeout=settings.timeout,
                follow_redirects=False,
                transport=transport,
            )

    def check(self):
        if self.stopped.is_set():
            raise ValueError("consecutive_api_errors")
        if self.should_stop and self.should_stop():
            raise ValueError("admin_control")

    def report(self):
        with self.lock:
            self.stats["completed"] = sum(len(rows) for rows in self.mapping.values())
            atomic_json(self.output / "progress.json", self.stats)
            if self.on_progress:
                self.on_progress(dict(self.stats))

    def decide(self, kind, row, candidates, artifact):
        names = {r["id"]: r["name"] for r in artifact["entities"]}
        relations = {r["id"]: r["name"] for r in artifact["relations"]}
        facts = [
            f
            for f in artifact["facts"]
            if row["id"] in ((f["source"], f["target"]) if kind == "entities" else (f["relation"],))
        ][:8]
        record_ids = {rid for fact in facts for rid in fact["record_ids"]}
        payload = {
            "kind": kind,
            "source": row,
            # Do not send growing record provenance or the full graph to the model.
            "candidates": [
                {
                    **{
                        key: candidate[key]
                        for key in (
                            "id",
                            "name",
                            "kind",
                            "scope",
                            "source_entity_id",
                            "definition",
                            "direction",
                        )
                        if key in candidate
                    },
                    "aliases": candidate.get("aliases", [])[:12],
                    "source_scopes": candidate.get("source_scopes", [])[:12],
                }
                for candidate in candidates
            ],
            "context": [
                {"triple": [names[f["source"]], relations[f["relation"]], names[f["target"]]]}
                for f in facts
            ],
            "records": [r for r in artifact["sources"] if r["record_id"] in record_ids][:8],
        }
        body = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            **self.settings.request_options(),
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "CanonicalDecision",
                    "strict": True,
                    "schema": Decision.model_json_schema(),
                },
            },
        }
        key = digest(body)
        cache = self.output / "decisions" / f"{key}.json"
        if cache.exists():
            decision = Decision.model_validate(read_json(cache))
        else:
            for attempt in range(10):
                self.check()
                with self.lock:
                    self.check()
                    if self.max_requests is not None and self.run_requests >= self.max_requests:
                        raise ValueError("request_limit")
                    self.run_requests += 1
                    self.stats["requests"] += 1
                    self.report()
                response = None
                with self.lock:
                    self.stats["in_flight"] += 1
                    self.report()
                started = time.monotonic()
                try:
                    response = self.client.post("chat/completions", json=body)
                except httpx.HTTPError:
                    pass
                finally:
                    with self.lock:
                        self.stats["in_flight"] -= 1
                        self.stats["request_seconds"] += time.monotonic() - started
                log = {
                    "request": body,
                    "status": response.status_code if response is not None else None,
                }
                if response is not None and response.status_code == 200:
                    raw = response.json()
                    log["raw_response"] = raw
                    atomic_json(self.output / "attempts" / f"{key}-{time.time_ns()}.json", log)
                    usage = raw.get("usage", {})
                    with self.lock:
                        self.stats["input_tokens"] += usage.get("prompt_tokens", 0)
                        self.stats["output_tokens"] += usage.get("completion_tokens", 0)
                        self.stats["consecutive_api_errors"] = 0
                    choice = raw["choices"][0]
                    if choice["finish_reason"] != "stop":
                        raise ValueError("Normalization output chưa hoàn tất")
                    decision = Decision.model_validate_json(choice["message"]["content"])
                    break
                atomic_json(self.output / "attempts" / f"{key}-{time.time_ns()}.json", log)
                with self.lock:
                    self.stats["api_errors"] += 1
                    self.stats["consecutive_api_errors"] += 1
                    self.report()
                    if self.stats["consecutive_api_errors"] >= 10:
                        self.stopped.set()
                        raise ValueError("consecutive_api_errors")
                retry_seconds = 2 ** (attempt + 1)
                with self.lock:
                    self.stats["retry_waiting"] += 1
                    self.stats["retry_seconds"] = retry_seconds
                    self.report()
                try:
                    for _ in range(retry_seconds):
                        self.check()
                        time.sleep(1)
                finally:
                    with self.lock:
                        self.stats["retry_waiting"] -= 1
                        if not self.stats["retry_waiting"]:
                            self.stats["retry_seconds"] = 0
                        self.report()
            else:
                raise ValueError("batch_retry_limit")
            if decision.match_id is not None and decision.match_id not in {
                r["id"] for r in candidates
            }:
                raise ValueError("Model chọn canonical ID ngoài top-K")
            atomic_json(cache, decision.model_dump())
        if decision.match_id is not None and decision.match_id not in {r["id"] for r in candidates}:
            raise ValueError("Checkpoint canonical ID ngoài top-K")
        with self.lock:
            self.stats["semantic_decisions"] += 1
        return decision

    def commit(self, kind, row, target, local):
        merged = {
            **target,
            "aliases": sorted(
                set(target.get("aliases", []) + row.get("aliases", []) + [row["name"]])
            ),
        }
        if kind == "entities":
            # Keep a known type; an unknown/default one yields to the incoming row's type.
            if target.get("semantic_type") in (None, "Unknown", "Object") and row.get(
                "semantic_type"
            ):
                merged["semantic_type"] = row["semantic_type"]
            merged["source_scopes"] = sorted(
                set(target.get("source_scopes", [target.get("scope")]) + [row["scope"]]) - {None}
            )
            merged["record_ids"] = sorted(
                set(target.get("record_ids", []) + row.get("record_ids", []))
            )
        self.catalog.store(kind, merged)
        if self.mapping[kind].get(row["id"]) != target["id"]:
            self.mapping[kind][row["id"]] = target["id"]
            self.ledger_dirty = True
        local[kind][row["id"]] = target["id"]
        self.report()

    def process(self, artifact):
        # Only the coordinator touches the catalog/encoder/mapping. Network calls overlap.
        local = {"entities": {}, "relations": {}}
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for kind in local:
                rows = artifact[kind]
                # Exact-only path: embed every row that will be stored in one encoder call.
                ready = {}
                if not self.semantic or kind == "relations":
                    pending_rows = [
                        dict(r)
                        for r in rows
                        if self.mapping[kind].get(r["id"]) not in self.catalog.rows[kind]
                        and (
                            r["name"] in CLOSED_RELATIONS
                            if kind == "relations"
                            else self.catalog.exact(kind, r) is None
                        )
                        and (not self.semantic or r["name"] in CLOSED_RELATIONS)
                    ]
                    vectors = self.catalog.embed_many(pending_rows)
                    ready = {r["id"]: v for r, v in zip(pending_rows, vectors, strict=True)}
                for start in range(0, len(rows), self.workers):
                    pending = []
                    for raw in rows[start : start + self.workers]:
                        self.check()
                        row = dict(raw)
                        if kind == "entities":
                            row["source_scopes"] = [row["scope"]]
                        previous = self.mapping[kind].get(row["id"])
                        target = self.catalog.rows[kind].get(previous)
                        closed_name = kind == "relations" and row["name"] in CLOSED_RELATIONS
                        if target is not None and closed_name and target["name"] != row["name"]:
                            target = None  # a closed relation never keeps another name
                        if target is None and closed_name:
                            # Same name only: aliases from earlier free-form merges (for
                            # example INCLUDES listing HAS_PART) must not rename it.
                            same = self.catalog.rows[kind].get(row["id"])
                            target = same if same and same["name"] == row["name"] else None
                        elif target is None:
                            target = self.catalog.exact(kind, row)
                            if target is not None:
                                self.stats["exact_matches"] += 1
                        if target is not None:
                            target = self.safe_target(kind, row, target, artifact, local)
                            with self.lock:
                                self.commit(kind, row, target, local)
                            continue
                        closed = kind == "relations" and row["name"] in CLOSED_RELATIONS
                        if not self.semantic or closed:
                            # Closed relation names never merge into free-form ones.
                            vector = ready.get(row["id"])
                            if vector is None:
                                vector = self.catalog.embed(row)
                            target = self.catalog.store(kind, dict(row), vector)
                            target = self.safe_target(kind, row, target, artifact, local)
                            with self.lock:
                                self.commit(kind, row, target, local)
                            continue
                        vector = self.catalog.embed(row)
                        self.stats["embedded"] += 1
                        candidates = self.catalog.candidates(
                            kind, row, vector, exclude=self.exclusions(kind, row, artifact, local)
                        )
                        future = (
                            pool.submit(self.decide, kind, row, candidates, artifact)
                            if candidates
                            else None
                        )
                        pending.append((row, vector, candidates, future))
                    for row, vector, candidates, future in pending:
                        decision = future.result() if future else None
                        self.check()
                        target = self.catalog.exact(kind, row)
                        if target is None:
                            # Another completed decision may have introduced a matching canonical.
                            fresh = self.catalog.candidates(
                                kind,
                                row,
                                vector,
                                exclude=self.exclusions(kind, row, artifact, local),
                            )
                            if {r["id"] for r in fresh} != {r["id"] for r in candidates}:
                                decision = (
                                    self.decide(kind, row, fresh, artifact) if fresh else None
                                )
                            target = (
                                self.catalog.rows[kind].get(decision.match_id) if decision else None
                            )
                        if target is None:
                            target = dict(row)
                            if kind == "relations" and decision and decision.definition:
                                target["definition"] = decision.definition
                            if vector_text(target) != vector_text(row):
                                vector = self.catalog.embed(target)
                            target = self.safe_target(kind, row, target, artifact, local)
                            target = self.catalog.store(kind, target, vector)
                        target = self.safe_target(kind, row, target, artifact, local)
                        with self.lock:
                            self.commit(kind, row, target, local)
        # Registry first, then the ledger: the ledger never points at unwritten rows.
        flush = getattr(self.catalog, "flush", None)
        if flush is not None:
            flush()
        # One ledger write per artifact: rewriting the whole mapping per row was quadratic.
        if self.ledger_dirty:
            atomic_json(self.ledger_path, self.mapping)
            self.ledger_dirty = False
        return remap(artifact, local, self.catalog)

    def safe_target(self, kind, row, target, artifact, local):
        """Every match path must preserve distinct endpoints before writing aliases/mapping."""
        excluded = self.exclusions(kind, row, artifact, local)
        if target["id"] not in excluded:
            return target
        separate = dict(row)
        if separate["id"] in excluded:
            # An earlier mapping already occupies this ID for the opposite endpoint.
            separate["id"] = digest(("distinct_endpoint", kind, row["id"], sorted(excluded)))
        if separate["id"] in excluded:
            raise ValueError("Không thể tách canonical endpoint")
        # store() runs only in commit, after all guards, so a rejected match adds no alias.
        return separate

    def exclusions(self, kind, row, artifact, local):
        excluded = set()
        if kind == "entities":
            for fact in artifact["facts"]:
                if row["id"] == fact["source"]:
                    excluded.add(local[kind].get(fact["target"], fact["target"]))
                if row["id"] == fact["target"]:
                    excluded.add(local[kind].get(fact["source"], fact["source"]))
        return excluded

    def close(self):
        if self.client is not None:
            self.client.close()
