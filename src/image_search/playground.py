"""Công cụ xem kế hoạch và kết quả từng bước; dùng chung SearchService."""

import logging
import time
from threading import Lock

from image_search.planner.schemas import QueryPlan
from image_search.search import display_order


class PlaygroundBusy(Exception):
    pass


class PlaygroundService:
    def __init__(self, search):
        self.search = search
        self.lock = Lock()

    def run(self, text, mode, method):
        # Không xếp hàng thêm lượt chạy nặng nếu người dùng bấm nhiều lần.
        if not self.lock.acquire(blocking=False):
            raise PlaygroundBusy
        try:
            return self._run(text, mode, method)
        finally:
            self.lock.release()

    def _run(self, text, mode, method):
        started = time.perf_counter()
        # Cùng cơ chế với màn hình tìm ảnh: bộ luật, không có kế hoạch thì tìm cả câu/paper.
        details = {}
        plan, _ = self.search.plan(text, details)
        route = (
            "heuristic"
            if plan is not None
            else "paper_fallback"
            if self.search.paper_enabled()
            else "whole_query"
        )
        planner = {
            "text": text,
            "status": "ok",
            "plan": plan.model_dump() if plan is not None else None,
            "draft": None,
            "error_code": None,
            "model_requested": None,
            "model_returned": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "estimated_cost_usd": 0,
            "latency_ms": (time.perf_counter() - started) * 1000,
            **details,
            "route": route,
        }
        # Kết quả chẩn đoán không chứa credentials hoặc đường dẫn file ảnh.
        result = {
            "text": text,
            "mode": mode,
            "method": method,
            "planner": planner,
            "execution": None,
            "timing_ms": {
                "planner": planner["latency_ms"],
                "startup": 0,
                "embedding": 0,
                "retrieval": 0,
                "total": 0,
            },
        }
        if mode == "search":
            # Planner lỗi vẫn tìm bằng nguyên câu để luôn có danh sách ảnh.
            ok = planner["status"] == "ok"
            plan = QueryPlan.model_validate(planner["plan"]) if ok and planner["plan"] else None
            if plan is not None and plan.needs_clarification:
                result["execution"] = {
                    "status": "needs_clarification",
                    "question": plan.clarification_question,
                    "groups": [],
                    "trace": [],
                }
            else:
                try:
                    result["execution"] = self.execute(text, plan, method, result["timing_ms"])
                except Exception as error:
                    logging.getLogger(__name__).warning(
                        "Playground retrieval failed: %s", type(error).__name__
                    )
                    result["execution"] = {
                        "status": "execution_error",
                        "message": (
                            "Retrieval chưa sẵn sàng. Kiểm tra dữ liệu, Qdrant, Neo4j và encoder."
                        ),
                        "groups": [],
                        "trace": [],
                    }
        result["timing_ms"]["total"] = (time.perf_counter() - started) * 1000
        return result

    def execute(self, text, plan, method, timing):
        begin = time.perf_counter()
        execution = self.search.retrieve(text, plan, method)
        timing.update(execution.pop("timing_ms"))
        elapsed = (time.perf_counter() - begin) * 1000
        # Phần còn lại sau các bước đã đo riêng; model đã nạp sẵn khi server khởi động.
        measured = ("embedding", "retrieval", "preparation", "queue", "paper_wait", "rerank")
        timing["startup"] = max(0.0, elapsed - sum(timing.get(k, 0) for k in measured))
        for group in execution["groups"]:
            scope = set(group.get("entity_scope") or [])
            group["results"] = display_order(group["results"])
            for row in group["results"]:
                matched = self.search.records_for(row["image_id"], scope)
                row["image_url"] = f"/v1/images/{row['image_id']}/thumbnail"
                row["entity_names"] = sorted({r["entity_name"] for r in matched})
                row["caption"] = matched[0].get("mo_ta", "")
        return execution
