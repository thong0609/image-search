"""Trả danh sách ảnh kiểu công cụ tìm ảnh: luôn có kết quả, mỗi mục tiêu một danh sách."""

import time

from image_search.adapters.qdrant.metadata import name_key
from image_search.planner.schemas import QueryPlan
from image_search.retrieval.executor import direct_steps
from image_search.retrieval.keyword import keyword_coverage


def target_texts(plan, text):
    """Câu tìm dự phòng: nguyên câu nếu một mục tiêu, nếu không thì phần riêng của mục tiêu."""
    if plan is None:
        return {"t1": text}
    targets = list(dict.fromkeys(step.target_id for step in plan.steps))
    if len(targets) == 1:
        return {targets[0]: text}
    return {
        target: " ".join(s.search_text for s in plan.steps if s.target_id == target)
        for target in targets
    }


def interleave(first, second):
    """Xen kẽ hai danh sách, giữ hạng 1 của danh sách đầu, bỏ ảnh trùng."""
    rows, seen = [], set()
    for n in range(max(len(first), len(second))):
        for source in (first, second):
            if n < len(source) and source[n]["image_id"] not in seen:
                seen.add(source[n]["image_id"])
                rows.append(source[n])
    return rows


def round_robin(lists):
    """Xen kẽ nhiều danh sách theo thứ tự, giữ hạng 1 của danh sách đầu, bỏ ảnh trùng."""
    rows, seen = [], set()
    for n in range(max((len(x) for x in lists), default=0)):
        for source in lists:
            if n < len(source) and source[n]["image_id"] not in seen:
                seen.add(source[n]["image_id"])
                rows.append(source[n])
    return rows


def leading_places(engine, rows, limit):
    """(entity nguồn, tên) của các ảnh đầu danh sách, theo thứ tự xuất hiện."""
    places = {}
    for row in rows:
        for record in engine.catalog.records.get(row["image_id"], []):
            places.setdefault(record["entity_id"], record["entity_name"])
            if len(places) == limit:
                return list(places.items())
    return list(places.items())


def named_in(query, name):
    """Tỷ lệ từ của tên nơi (bỏ phần trong ngoặc) xuất hiện trong câu hỏi."""
    words = name_key(name.split("(")[0]).split()
    asked = set(name_key(query).split())
    return sum(w in asked for w in words) / len(words) if words else 0.0


def expand_places(engine, whole, query, vector, method, size):
    places = leading_places(engine, whole, engine.settings.place_expansion)
    # Câu đã gọi tên nơi thì tìm cả câu đã đúng nơi; mở rộng chỉ dành cho nơi suy từ manh mối.
    if places and named_in(query, places[0][1]) >= (engine.settings.place_named_coverage):
        return whole
    # Nơi đã chiếm nhiều chỗ trong top 10 thì danh sách đã phủ nơi đó; chèn thêm chỉ đẩy ảnh khác.
    if (
        places
        and sum(
            any(
                # Nơi có thể có nhiều entity trùng tên: so theo tên, không theo id.
                named_in(r["entity_name"], places[0][1]) >= engine.settings.place_named_coverage
                for r in engine.catalog.records.get(row["image_id"], [])
            )
            for row in whole[:10]
        )
        >= engine.settings.place_covered
    ):
        return whole
    scoped = [
        [
            {**row, "source": "query"}
            for row in engine.search(
                query, vector, "keyword" if vector is None else method, size, entity_ids={place}
            )
        ]
        for place, _ in places
    ]
    keep = engine.settings.place_keep
    head = whole[:keep]
    seen = {row["image_id"] for row in head}
    tail = [
        [row for row in rows if row["image_id"] not in seen] for rows in (whole[keep:], *scoped)
    ]
    return head + round_robin(tail)


def append(first, second):
    seen = {row["image_id"] for row in first}
    return first + [row for row in second if row["image_id"] not in seen]


def tied_places(result, plan, target_id):
    """Các nơi bằng điểm của bước nhận diện; không chọn được một thì lấy ảnh của tất cả."""
    steps = {s.id: s for s in plan.steps} if plan else {}
    for item in result["trace"]:
        if item["status"] == "ambiguous_entity" and steps[item["step_id"]].target_id == target_id:
            return set(item.get("tied_entity_ids", []))
    return set()


def tag_matches(engine, rows, text, verified):
    """strong: ảnh thuộc nơi graph đã xác minh hoặc metadata phủ đủ câu; còn lại related."""
    if not rows:
        return []
    coverage = keyword_coverage(text, engine.keyword)
    threshold = engine.settings.keyword_match_coverage
    return [
        {
            **row,
            "match": "strong"
            if verified
            and row["source"] == "place"
            or coverage.get(row["image_id"], 0) >= threshold
            else "related",
        }
        for row in rows
    ]


def search_list(engine, encoder, text, plan, method="hybrid"):
    """plan=None khi planner lỗi: tìm bằng nguyên câu. Câu cần làm rõ vẫn hỏi lại."""
    plan = None if plan is None else QueryPlan.model_validate(plan)
    if plan is not None and plan.needs_clarification:
        return {**engine.execute(plan), "timing_ms": {"embedding": 0, "retrieval": 0}}
    steps = direct_steps(plan) if plan else []
    texts = target_texts(plan, text)
    vectors, fallback_vectors, started = {}, {}, time.perf_counter()
    if method != "keyword":
        requested = [s.search_text for s in steps] + list(texts.values())
        # Step and fallback texts often coincide: encode each distinct text once.
        unique = list(dict.fromkeys(requested))
        encoded, encoded_details = encoder.encode_texts(unique)
        position = {text: i for i, text in enumerate(unique)}
        array = [encoded[position[t]] for t in requested]
        details = [encoded_details[position[t]] for t in requested]
        if any(d["truncated"] for d in details[: len(steps)]):
            raise ValueError("Query bị cắt token; không tiếp tục retrieval")
        vectors = {s.id: v for s, v in zip(steps, array, strict=False)}
        # Câu dự phòng quá dài cho encoder thì chỉ dùng BM25, không dùng vector bị cắt.
        fallback_vectors = {
            target: vector
            for target, vector, detail in zip(
                texts, array[len(steps) :], details[len(steps) :], strict=True
            )
            if not detail["truncated"]
        }
    embedded = time.perf_counter()
    result = (
        engine.execute(plan, method, vectors)
        if plan
        else {"status": "planner_error", "groups": [], "trace": [], "limitations": []}
    )
    groups = {group["target_id"]: group for group in result["groups"]}
    size, output = engine.settings.list_size, []
    for target, query in texts.items():
        vector = fallback_vectors.get(target)
        constrained = bool(
            plan and any(s.target_id == target and s.graph_pattern for s in plan.steps)
        )
        if constrained:
            group = groups.get(target)
            if group is None:
                raise ValueError("Thiếu kết quả graph có điều kiện")
            rows = [{**row, "source": "place"} for row in group["candidates"][:size]]
            verified = group["verification_status"] == "trusted_metadata_scope"
            output.append(
                {
                    **group,
                    "selection_limit": size,
                    "results": tag_matches(engine, rows, query, verified),
                    "resolution_status": group["status"],
                    "graph_constrained": True,
                }
            )
            continue
        whole = engine.search(
            query, vector, "keyword" if vector is None else method, engine.settings.top_k
        )
        whole = [{**row, "source": "query"} for row in whole]
        if plan is None and engine.settings.place_expansion:
            whole = expand_places(engine, whole, query, vector, method, size)
        group = groups.get(target) or {
            "target_id": target,
            "step_id": None,
            "search_text": query,
            "requested_count": None,
            "status": "planner_error",
            "entity_scope": None,
            "candidates": [],
            "results": [],
            "verification_status": "unverified",
        }
        found = group["candidates"] if group["results"] else []
        guessed = group["verification_status"] == "visual_bridge_unverified"
        tied = tied_places(result, plan, target)
        if not found and tied:
            step = next(
                s for s in plan.steps if s.target_id == target and s.action == "retrieve_images"
            )
            found, guessed = (
                engine.search(
                    step.search_text,
                    vectors.get(step.id),
                    method,
                    engine.settings.top_k,
                    entity_ids=engine.graph_store.source_ids(tied),
                ),
                True,
            )
        found = [{**row, "source": "place"} for row in found]
        # Nơi suy đoán có thể sai nên xen kẽ; phạm vi chắc chắn đứng trước, phần sau chỉ lấp.
        rows = interleave(found, whole) if guessed else append(found, whole)
        verified = not guessed and group["verification_status"] == "trusted_metadata_scope"
        output.append(
            {
                **group,
                "status": group["status"] if found else "fallback_results",
                "resolution_status": group["status"],
                "selection_limit": size,
                "results": tag_matches(engine, rows[:size], query, verified),
            }
        )
    fallback = all(g["status"] == "fallback_results" for g in output)
    return {
        **result,
        "status": "fallback_results" if fallback else "candidate_results",
        "groups": output,
        "timing_ms": {
            "embedding": (embedded - started) * 1000,
            "retrieval": (time.perf_counter() - embedded) * 1000,
        },
    }
