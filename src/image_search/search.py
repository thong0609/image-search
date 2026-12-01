"""Tìm ảnh cho giao diện: giữ engine/encoder dùng chung, phục vụ ảnh trong corpus."""

import copy
import logging
import os
import tempfile
import time
from pathlib import Path
from threading import Lock

from PIL import Image, ImageOps

from image_search.config import current_settings
from image_search.planner.cache import PlanCache, normalize_query
from image_search.planner.heuristic import Decision, HeuristicPlanner
from image_search.planner.schemas import QueryPlan
from image_search.planner.settings import PlannerSettings
from image_search.timing import profile_result, span, timed

THUMBNAIL_SIZE = (640, 480)


class SearchService:
    def __init__(self, thumbnail_dir):
        # Encoder/engine chỉ chạy một lượt tại một thời điểm; planner không bị khóa.
        self.lock = Lock()
        self.thumbnail_dir = Path(thumbnail_dir)
        self.engine = None
        self.encoder = None
        self.images = {}
        self.library = None
        self.index = None
        self.loaded_graph_config = None
        self.loaded_config_id = None
        self.background_preparation = False
        self.refresh_requested = None
        self.local_planner = HeuristicPlanner()
        self.plans = PlanCache(PlannerSettings().cache_size)
        self.paper = None
        self.paper_pool = None
        self.reranker = None
        self.reranker_model = None

    def load(self, needs_encoder=True, *, refresh=False):
        from image_search.embedding.settings import EmbeddingSettings
        from image_search.embedding.siglip2 import Siglip2Embedding
        from image_search.retrieval.runtime import load_engine
        from image_search.retrieval.settings import RetrievalSettings

        if self.loaded_snapshot_current(needs_encoder):
            return
        embedding = EmbeddingSettings()
        retrieval = RetrievalSettings()
        graph_settings = None
        active = None
        if self.library is not None:
            from image_search.graph.settings import GraphSettings

            with self.library.engine.connect() as conn:
                active = self.library.active_config(conn)
            if (
                self.background_preparation
                and not refresh
                and (self.engine is None or self.loaded_config_id != active["id"])
            ):
                if self.refresh_requested:
                    self.refresh_requested()
                raise ValueError("Phiên bản mới đang được chuẩn bị ở nền")
            collection = active["vector_index"].get("collection", retrieval.qdrant_collection)
            retrieval = retrieval.model_copy(update={"qdrant_collection": collection})
            graph_settings = GraphSettings().model_copy(
                update={
                    "open_generation": active["graph_config"].get("open_generation"),
                    "registry_collection": active["graph_config"].get("registry_collection"),
                    "open_hash": active["graph_config"].get("open_hash"),
                    "dataset_id": active["graph_config"].get(
                        "dataset_id", GraphSettings().dataset_id
                    ),
                }
            )
            if self.engine is not None and (
                self.engine.vector_store.collection != collection
                or self.loaded_graph_config != active["graph_config"]
                or self.loaded_config_id != active["id"]
            ):
                if self.background_preparation and not refresh:
                    if self.refresh_requested:
                        self.refresh_requested()
                    raise ValueError("Phiên bản mới đang được chuẩn bị ở nền")
                self.engine.vector_store.client.close()
                self.engine.graph_store.driver.close()
                self.engine = None
        if self.engine is None:
            engine, corpus, index = load_engine(embedding, retrieval, graph_settings=graph_settings)
            self.engine = engine
            self.loaded_graph_config = active["graph_config"] if active else None
            self.index = index
            self.loaded_config_id = active["id"] if active else None
            if self.encoder is not None:
                old = self.encoder.index
                keys = ("model", "revision", "preprocessing", "libraries")
                compatible = (
                    all(old["config"].get(k) == index["config"].get(k) for k in keys)
                    and old["processor_sha256"] == index["processor_sha256"]
                    and old["shape"][1] == index["shape"][1]
                )
                self.encoder.vector_store.client.close()
                if compatible:
                    self.encoder.index = index
                    self.encoder.corpus = corpus
                    self.encoder.vector_store = engine.vector_store
                else:
                    self.encoder = None
            self.local_planner = HeuristicPlanner(
                getattr(engine.graph_store, "planner_entities", ())
            )
            self.images = {r["image_id"]: Path(r["local_path"]) for r in corpus["images"]}
        if self.library is not None:
            self.library.validate_index(self.index)
        if needs_encoder and self.encoder is None:
            self.encoder = Siglip2Embedding(embedding, collection=retrieval.qdrant_collection)

    def loaded_snapshot_current(self, needs_encoder):
        """One catalog query when the active snapshot is already loaded (hot request path)."""
        if (
            self.library is None
            or self.engine is None
            or self.index is None
            or (needs_encoder and self.encoder is None)
        ):
            return False
        with self.library.engine.connect() as conn:
            active = self.library.active_config(conn)
        if (
            active["id"] != self.loaded_config_id
            or active["graph_config"] != self.loaded_graph_config
            or active["vector_index"].get("collection") != self.engine.vector_store.collection
        ):
            return False
        self.library.check_index(active["vector_index"], self.index)
        return True

    def snapshot_changed(self):
        if self.library is None or self.loaded_config_id is None:
            return False
        with self.library.engine.connect() as conn:
            return self.library.active_config(conn)["id"] != self.loaded_config_id

    def prepare(self):
        """Load corpus/BM25/graph/model and warm inference before accepting searches."""
        with self.lock:
            self.load(refresh=True)
            vectors, _ = self.encoder.encode_texts(["ảnh"])
            self.engine.search("ảnh", vectors[0], "hybrid", 1)
            paper = self.paper_fallback()  # loads snapshot, gazetteer and parser when enabled
            if paper is not None:
                paper.warm()
            self.load_reranker()

    WARMUP_QUERY = "ảnh khu chợ có cổng màu đỏ"

    def warm_requests(self):
        """One request-shaped run (rule planner, visible-image filter, paper, rerank); no LLM."""
        try:
            self.local_plan(self.WARMUP_QUERY)
            self.retrieve(self.WARMUP_QUERY, None)
        except Exception as error:  # noqa: BLE001 - warm-up must never block readiness
            logging.getLogger(__name__).warning("Request warm-up failed: %s", type(error).__name__)

    def local_plan(self, text):
        with span("planner_settings_ms"):
            disabled = current_settings(PlannerSettings).local_mode == "off"
        if disabled:
            return Decision(None, "disabled")
        # Refresh active snapshot before using its names. No per-query graph name lookup.
        with self.lock:
            with span("planner_load_ms"):
                self.load(False)
            with span("planner_rules_ms"):
                return self.local_planner.decide(text)

    @timed("planner_ms")
    def plan(self, text, diagnostics=None):
        """(Kế hoạch hoặc None nếu planner không dùng được, có lấy từ cache không)."""
        with span("planner_settings_ms"):
            settings = current_settings(PlannerSettings)
        with self.lock, span("planner_load_ms"):
            self.load(False)
            open_graph = (
                self.engine.graph_store
                if self.engine is not None
                and getattr(self.engine.graph_store, "open_graph_enabled", False) is True
                else None
            )
        decision = self.local_plan(text)
        if diagnostics is not None:
            diagnostics.update(decision.metadata())
        if decision.plan is not None and not (
            open_graph and any(s.action == "resolve_entity" or s.graph for s in decision.plan.steps)
        ):
            return decision.plan, False
        with span("planner_settings_ms"):
            paper = decision.plan is None and self.paper_enabled()
        if paper:
            # Structured fallback replaces the online planner: no LLM wait (P90 budget).
            return None, False
        # Imported only on the LLM path: the OpenAI SDK costs ~0.5 s on first import.
        from image_search.planner.router import PROMPT, make_client, route_query

        def create():
            with make_client(settings) as client:
                if open_graph is not None:
                    from image_search.planner.open_graph import route_open

                    return route_open(text, open_graph, settings, client, diagnostics)
                result = route_query(text, settings, client)
            if result["status"] != "ok":
                logging.getLogger(__name__).warning("Planner error: %s", result["error_code"])
                return None
            return QueryPlan.model_validate(result["plan"])

        # Đổi prompt/model/mức suy luận thì kế hoạch cũ không được dùng lại.
        from image_search.planner.open_graph import PROMPT as OPEN_PROMPT

        key = (
            normalize_query(text),
            OPEN_PROMPT if open_graph else PROMPT,
            settings.model,
            settings.reasoning_effort,
            open_graph.graph_hash if open_graph else None,
        )
        try:
            return self.plans.get_or_create(key, create)
        except ValueError as error:
            logging.getLogger(__name__).warning("Planner unavailable: %s", type(error).__name__)
            if open_graph is not None:
                raise
            return None, False

    @staticmethod
    def paper_enabled():
        from image_search.planner.paper.service import PaperSettings

        return current_settings(PaperSettings).fallback

    def paper_fallback(self):
        """Paper planner for the active open-graph generation; None when unavailable."""
        if not self.paper_enabled() or self.engine is None:
            return None
        graph = self.engine.graph_store
        if not getattr(graph, "open_graph_enabled", False):
            return None
        if self.paper is None or self.paper.generation != graph.settings.open_generation:
            from concurrent.futures import ThreadPoolExecutor

            from image_search.planner.paper.service import PaperFallback

            self.paper = PaperFallback(graph, self.engine.vector_store.client, self.engine.catalog)
            self.paper_pool = self.paper_pool or ThreadPoolExecutor(2, "paper-fallback")
        return self.paper

    def retrieve(self, text, plan, method="hybrid", filters=None):
        from image_search.retrieval.listing import search_list

        waiting = time.perf_counter()
        with self.lock:
            wait_ms = (time.perf_counter() - waiting) * 1000
            prepared = time.perf_counter()
            self.load(method != "keyword")
            engine = copy.copy(self.engine)
            if self.library is not None:
                engine.visible_images = self.library.visible()
            if filters:
                engine.filtered_images = self.matching_images(filters)
            fallback = self.paper_fallback() if plan is None else None
            prepare_ms = (time.perf_counter() - prepared) * 1000
            pending = None
            if fallback is not None:
                from image_search.planner.paper.service import safe_scopes

                # Parsed and executed in parallel with whole-query retrieval.
                pending = self.paper_pool.submit(safe_scopes, fallback, text)
            result = search_list(engine, self.encoder, text, plan, method)
            result["timing_ms"].update(queue=wait_ms, preparation=prepare_ms)
        if pending is not None:
            self.apply_paper(fallback, pending, result)
        if self.reranker is not None and engine.settings.rerank_model:
            from image_search.retrieval.rerank import rerank_groups

            started = time.perf_counter()
            rerank_groups(self.reranker, engine.catalog, result, text, engine.settings.rerank_top)
            result["timing_ms"]["rerank"] = (time.perf_counter() - started) * 1000
        return result

    def load_reranker(self):
        """Cross-encoder when configured; loaded once and reused across snapshots."""
        settings = self.engine.settings
        if not settings.rerank_model:
            self.reranker = None
        elif self.reranker is None or self.reranker_model != settings.rerank_model:
            from image_search.retrieval.rerank import CrossEncoderReranker

            self.reranker = CrossEncoderReranker(settings.rerank_model, settings.rerank_threads)
            self.reranker_model = settings.rerank_model

    @staticmethod
    def apply_paper(fallback, pending, result):
        from concurrent.futures import TimeoutError as FutureTimeout

        waited = time.perf_counter()
        try:
            tiers, details, _, graph_scopes, _ = pending.result(timeout=fallback.settings.timeout)
        except FutureTimeout:
            tiers, details, graph_scopes = [], {"mode": "timeout"}, set()
        timing = result["timing_ms"]
        timing["paper_pending"] = (time.perf_counter() - waited) * 1000
        for name, value in details.get("timing_ms", {}).items():
            timing[f"paper_{name}"] = value
        if any(tiers):
            fallback.rerank(result, tiers)
        if graph_scopes and tiers[0]:
            # Tầng đầu có bằng chứng graph (giao với địa danh nếu có).
            fallback.mark_strong(result, tiers[0])
        result["paper_fallback"] = details
        result["timing_ms"]["paper_wait"] = (time.perf_counter() - waited) * 1000

    def records_for(self, image_id, scope):
        """Record thuộc nơi chứa; ảnh từ câu tìm chung có thể nằm ngoài phạm vi đó."""
        records = self.engine.catalog.records[image_id]
        return [r for r in records if r["entity_id"] in scope] or records

    def matching_images(self, filters):
        allowed = (
            self.library.visible(filters["collection_ids"])
            if self.library and filters.get("collection_ids")
            else set(self.images)
        )
        result = set()
        for iid in allowed:
            rows = self.engine.catalog.records.get(iid, [])
            if not rows:
                continue
            row = rows[0]
            width, height = row.get("actual_width"), row.get("actual_height")
            if filters.get("min_width") and (not width or width < filters["min_width"]):
                continue
            if filters.get("min_height") and (not height or height < filters["min_height"]):
                continue
            orientation = filters.get("orientation")
            if orientation:
                if not width or not height:
                    continue
                actual = (
                    "landscape" if width > height else "portrait" if height > width else "square"
                )
                if actual != orientation:
                    continue
            result.add(iid)
        return result

    @profile_result
    def search(self, text, filters=None):
        started = time.perf_counter()
        planner = {}
        with span("plan_total_ms"):
            plan, cached = self.plan(text, diagnostics=planner)
        result = (
            self.retrieve(text, plan, filters=filters) if filters else self.retrieve(text, plan)
        )
        groups = []
        for group in result["groups"]:
            scope = set(group.get("entity_scope") or [])
            items = []
            # Ảnh khớp lên trước, giữ thứ hạng trong từng tầng; giao diện chèn vạch ngăn.
            ranked = sorted(group["results"], key=lambda r: r.get("match") != "strong")
            for row in ranked:
                record = self.records_for(row["image_id"], scope)[0]
                items.append(
                    {
                        "id": row["image_id"],
                        "record_id": record.get("record_id"),
                        "match": row.get("match", "related"),
                        "title": record["entity_name"],
                        "caption": record.get("mo_ta") or "",
                        "width": record.get("actual_width"),
                        "height": record.get("actual_height"),
                        "source_url": record.get("page_url") or None,
                        "source_name": record.get("image_domain") or None,
                    }
                )
            groups.append(
                {
                    "id": group["target_id"],
                    "label": group["search_text"],
                    "approximate": group["status"] == "fallback_results",
                    "items": items,
                }
            )
        return {
            "query": text,
            "question": result.get("question"),
            "planned": plan is not None,
            "plan_cached": cached,
            "planner": {**planner, "cached": cached},
            "timing_ms": result.get("timing_ms", {}),
            "paper_fallback": result.get("paper_fallback"),
            "groups": groups,
            "took_ms": (time.perf_counter() - started) * 1000,
        }

    def image_path(self, image_id):
        if self.library is not None:
            self.library.require_visible(image_id)
        path = self.images.get(image_id)
        return path if path is not None and path.is_file() else None

    def thumbnail_path(self, image_id):
        """Ảnh thu nhỏ tạo khi cần, lưu lại trên đĩa."""
        source = self.image_path(image_id)
        if source is None:
            return None
        target = self.thumbnail_dir / f"{image_id}.jpg"
        if target.is_file():
            return target
        self.thumbnail_dir.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            image.draft("RGB", THUMBNAIL_SIZE)
            thumbnail = ImageOps.exif_transpose(image).convert("RGB")
        thumbnail.thumbnail(THUMBNAIL_SIZE)
        # Ghi file tạm rồi đổi tên để request song song không đọc ảnh dở dang.
        handle, name = tempfile.mkstemp(dir=self.thumbnail_dir, suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as stream:
                thumbnail.save(stream, "JPEG", quality=82, optimize=True)
            os.replace(name, target)
        except Exception:
            Path(name).unlink(missing_ok=True)
            raise
        return target

    def close(self):
        if self.paper_pool is not None:
            self.paper_pool.shutdown(wait=False, cancel_futures=True)
        if self.encoder is not None:
            self.encoder.vector_store.client.close()
        if self.engine is not None:
            self.engine.vector_store.client.close()
            self.engine.graph_store.driver.close()
