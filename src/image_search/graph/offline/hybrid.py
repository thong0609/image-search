"""Hybrid extraction: rule facts as the base, an LLM adds missing facts in a closed schema.

The model sees the record's caption, place name and the facts the rules already found,
and may only answer with relation groups from `planner/paper/relations.py` and the fixed
entity types. Every added fact must name endpoints that occur in that record's text;
others are dropped as ungrounded. Requests are checkpointed by content digest.
Experimental: docs/plans/rule-based-graph-extraction.md.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import httpx

from image_search.files import read_json
from image_search.graph.offline.extract import atomic_json
from image_search.planner.paper.relations import GROUPS
from image_search.planner.paper.resources import normalize

TYPES = [
    "Place", "PlacePart", "Object", "Person", "Plant", "Animal", "Text", "SceneElement",
    "Time", "Concept", "Event", "GeographicArea", "Color", "Material", "Shape",
    "Dimension", "Style", "State",
]  # fmt: skip
RELATIONS = [name for name, _pattern, _literals in GROUPS]
HINTS = "\n".join(f"- {name}: {', '.join(literals[:6])}" for name, _p, literals in GROUPS)

PROMPT = f"""Bạn bổ sung quan hệ giữa các thực thể cho graph tìm ảnh tiếng Việt.
Mỗi record gồm tên địa điểm (entity_name), caption mô tả ảnh và các fact đã trích bằng luật.
Nhiệm vụ: chỉ trả về các fact CÒN THIẾU mà caption hoặc tên địa điểm nêu ra.

Quy tắc:
1. Chỉ dùng thông tin có trong caption/tên; không suy đoán điều văn bản không nói.
2. Tên thực thể là cụm danh từ ngắn, viết đúng như trong văn bản (giữ dấu).
3. Thuộc tính (màu, chất liệu, hình dạng, kích thước, phong cách, trạng thái, thời gian)
   là thực thể riêng với type tương ứng, ví dụ "cổng sắt trắng" → cổng MADE_OF sắt,
   cổng HAS_COLOR trắng.
4. Quan hệ chỉ chọn trong danh sách dưới (chiều: source → target); không lặp lại fact
   đã có trong rule_facts; nếu không có gì thêm thì trả về danh sách rỗng.

Quan hệ và từ gợi ý:
{HINTS}
"""


def output_schema():
    fact = {
        "type": "object",
        "additionalProperties": False,
        "required": ["source", "source_type", "relation", "target", "target_type"],
        "properties": {
            "source": {"type": "string"},
            "source_type": {"type": "string", "enum": TYPES},
            "relation": {"type": "string", "enum": RELATIONS},
            "target": {"type": "string"},
            "target_type": {"type": "string", "enum": TYPES},
        },
    }
    record = {
        "type": "object",
        "additionalProperties": False,
        "required": ["record_id", "facts"],
        "properties": {
            "record_id": {"type": "string"},
            "facts": {"type": "array", "items": fact},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["records"],
        "properties": {"records": {"type": "array", "items": record}},
    }


def batches(records, rule_facts, size=8):
    """Records grouped by place, `size` per request, each with its rule facts."""
    by_scope = {}
    for record in sorted(records, key=lambda r: (r["entity_id"], r["record_id"])):
        by_scope.setdefault(record["entity_id"], []).append(
            dict(
                record_id=record["record_id"],
                entity_name=record["entity_name"],
                caption=record.get("mo_ta") or "",
                rule_facts=rule_facts.get(record["record_id"], []),
            )
        )
    return [
        dict(entity_id=scope, records=rows[i : i + size])
        for scope, rows in by_scope.items()
        for i in range(0, len(rows), size)
    ]


def grounded(fact, record):
    text = normalize(record["entity_name"] + " " + record["caption"])
    return all(
        normalize(fact[key]) and f" {normalize(fact[key])} " in f" {text} "
        for key in ("source", "target")
    )


class HybridExtractor:
    def __init__(self, settings, output):
        settings.validate_endpoint()
        settings.require_key()
        self.settings, self.output = settings, Path(output)
        self.config = dict(
            model=settings.model,
            prompt=PROMPT,
            schema=output_schema(),
            request_options=settings.request_options(),
        )
        (self.output / "responses").mkdir(parents=True, exist_ok=True)

    def request(self, client, batch):
        key = sha256(
            json.dumps({"config": self.config, "input": batch}, sort_keys=True).encode()
        ).hexdigest()
        path = self.output / "responses" / f"{key}.json"
        if path.exists():
            saved = read_json(path)
            return saved | {"cached": True}
        body = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(batch, ensure_ascii=False)},
            ],
            **self.settings.request_options(),
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "MissingFacts", "strict": True, "schema": output_schema()},
            },
        }
        error = None
        for _attempt in range(self.settings.retries + 1):
            started = time.perf_counter()
            try:
                response = client.post("chat/completions", json=body)
                if response.status_code != 200:
                    raise ValueError(f"Provider HTTP {response.status_code}")
                raw = response.json()
                choice = raw["choices"][0]
                if choice["finish_reason"] != "stop":
                    raise ValueError("Incomplete output")
                parsed = json.loads(choice["message"]["content"])
                expected = {r["record_id"] for r in batch["records"]}
                if {r["record_id"] for r in parsed["records"]} - expected:
                    raise ValueError("Unknown record_id in output")
                saved = dict(
                    input=batch,
                    output=parsed,
                    usage=raw.get("usage", {}),
                    seconds=time.perf_counter() - started,
                )
                atomic_json(path, saved)
                return saved | {"cached": False}
            except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError) as exc:
                error = f"{type(exc).__name__}: {exc}"
        return {"input": batch, "error": error, "cached": False}

    def run(self, groups, workers=8):
        with (
            httpx.Client(
                base_url=self.settings.base_url.rstrip("/") + "/",
                headers={"Authorization": "Bearer " + self.settings.api_key.get_secret_value()},
                timeout=self.settings.timeout,
                follow_redirects=False,
            ) as client,
            ThreadPoolExecutor(workers) as pool,
        ):
            return list(pool.map(lambda batch: self.request(client, batch), groups))


def added_facts(results):
    """(record, fact) pairs from successful responses, split into grounded and dropped."""
    kept, dropped = [], []
    for result in results:
        if "output" not in result:
            continue
        records = {r["record_id"]: r for r in result["input"]["records"]}
        for answer in result["output"]["records"]:
            record = records[answer["record_id"]]
            for fact in answer["facts"]:
                (kept if grounded(fact, record) else dropped).append((record, fact))
    return kept, dropped
