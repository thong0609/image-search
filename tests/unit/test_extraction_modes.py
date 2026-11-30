"""Offline extraction modes: rules (no LLM), hybrid (closed schema), llm (unchanged)."""

import json
from unittest.mock import patch

import httpx
import pytest

from image_search.files import read_json
from image_search.graph.offline.extract import Settings
from image_search.graph.offline.modes import graph_mode, hybrid_output, rule_output
from image_search.graph.offline.parallel import run_parallel
from image_search.graph.offline.registry import build

GROUP = {
    "entity_id": "place-A",
    "records": [
        {"record_id": "r1", "entity_name": "Chợ A", "caption": "Cổng sắt trắng của chợ."},
        {"record_id": "r2", "entity_name": "Chợ A", "caption": "Quầy bán mũ trong chợ."},
    ],
}


class FakeRules:
    """Stands in for the Stanza-based extractor: fixed facts per record."""

    facts = {
        "r1": ([["cổng", "MADE_OF", "sắt"]], {"cổng": "PlacePart", "sắt": "Material"}),
        "r2": ([], {}),
    }

    def record(self, record):
        return self.facts[record["record_id"]]


def test_rules_mode_needs_no_key_and_makes_no_request(tmp_path):
    settings = Settings(_env_file=None, api_key=None)
    with patch("image_search.graph.offline.parallel.httpx.Client", side_effect=AssertionError):
        result = run_parallel(
            [GROUP], tmp_path, settings, workers=2, mode="rules", extractor=FakeRules()
        )
    assert result["state"] == "completed"
    saved = read_json(tmp_path / "extractions.json")[0]
    assert saved["config"]["mode"] == "rules" and saved["usage"] == {}
    assert saved["output"]["records"][0]["triples"] == [["cổng", "MADE_OF", "sắt"]]
    assert saved["types"]["r1"]["sắt"] == "Material"


def test_llm_modes_require_a_key():
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        run_parallel([GROUP], "unused", Settings(_env_file=None, api_key=None), mode="hybrid")


def test_hybrid_merges_grounded_additions_and_keeps_rule_facts(tmp_path):
    answer = {
        "records": [
            {
                "record_id": "r1",
                "facts": [
                    dict(source="cổng", source_type="PlacePart", relation="HAS_COLOR",
                         target="trắng", target_type="Color"),
                    dict(source="cổng", source_type="PlacePart", relation="HAS_COLOR",
                         target="đỏ", target_type="Color"),  # not in the caption
                ],
            },
            {"record_id": "unknown", "facts": []},  # ignored, never fails the batch
        ]
    }  # fmt: skip

    def handler(request):
        body = json.loads(request.content)
        prompt_input = json.loads(body["messages"][1]["content"])
        assert prompt_input["records"][0]["rule_facts"] == [["cổng", "MADE_OF", "sắt"]]
        assert body["response_format"]["json_schema"]["name"] == "MissingFacts"
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1/"
    )
    with patch("image_search.graph.offline.parallel.httpx.Client", return_value=client):
        result = run_parallel(
            [GROUP], tmp_path, Settings(_env_file=None, api_key="test"),
            workers=1, mode="hybrid", extractor=FakeRules(),
        )  # fmt: skip
    assert result["state"] == "completed"
    saved = read_json(tmp_path / "extractions.json")[0]
    triples = saved["output"]["records"][0]["triples"]
    assert triples == [["cổng", "MADE_OF", "sắt"], ["cổng", "HAS_COLOR", "trắng"]]
    assert saved["types"]["r1"]["trắng"] == "Color" and saved["dropped_ungrounded"] == 1
    assert saved["output"]["records"][1] == {"record_id": "r2", "triples": []}


def test_llm_mode_keeps_the_original_checkpoint_config(tmp_path):
    def handler(request):
        group = json.loads(json.loads(request.content)["messages"][1]["content"])
        out = {"records": [{"record_id": r["record_id"], "triples": []} for r in group["records"]]}
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(out)}}]},
        )

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1/"
    )
    with patch("image_search.graph.offline.parallel.httpx.Client", return_value=client):
        run_parallel([GROUP], tmp_path, Settings(_env_file=None, api_key="test"), workers=1)
    config = read_json(tmp_path / "run.json")["config"]
    assert "mode" not in config and "rules" not in config


def test_types_reach_registry_entities():
    output, types = rule_output(GROUP, FakeRules())
    artifact = build([{"input": GROUP, "output": output, "types": types}])
    by_name = {e["name"]: e for e in artifact["entities"]}
    assert by_name["sắt"]["semantic_type"] == "Material"
    assert by_name["cổng"]["semantic_type"] == "PlacePart"


def test_hybrid_output_rejects_relations_outside_the_closed_set():
    base, types = rule_output(GROUP, FakeRules())
    answer = json.dumps(
        {
            "records": [
                {
                    "record_id": "r2",
                    "facts": [
                        dict(source="quầy", source_type="PlacePart", relation="SELLS_HATS",
                             target="mũ", target_type="Object"),
                    ],
                }
            ]
        }
    )  # fmt: skip
    output, _types, dropped = hybrid_output(answer, GROUP, base, types)
    assert output["records"][1]["triples"] == [] and dropped == 1


def test_job_mode_defaults_to_llm_for_jobs_created_before_modes():
    assert graph_mode({"payload": {"graph": {"enabled": True}}}) == "llm"
    assert graph_mode({"payload": {"graph": {"mode": "rules"}}}) == "rules"
    with pytest.raises(ValueError):
        graph_mode({"payload": {"graph": {"mode": "magic"}}})


def test_closed_relations_never_merge_and_rules_mode_has_no_client(tmp_path):
    from image_search.graph.offline.normalize import IncrementalNormalizer

    class Catalog:
        def __init__(self):
            self.rows = {"entities": {}, "relations": {}}
            self.embedded = 0
            self.vector_sources = []

        def exact(self, kind, row):
            return self.rows[kind].get(row["id"])

        def embed(self, row):
            return [1.0]

        def embed_many(self, rows):
            return [[1.0] for _ in rows]

        def store(self, kind, row, vector=None):
            self.rows[kind][row["id"]] = row
            return row

        def candidates(self, *args, **kwargs):
            raise AssertionError("closed relations / rules mode never look for candidates")

    output, types = rule_output(GROUP, FakeRules())
    artifact = build([{"input": GROUP, "output": output, "types": types}])
    catalog = Catalog()
    normalizer = IncrementalNormalizer(
        catalog, Settings(_env_file=None, api_key=None), tmp_path, semantic=False
    )
    assert normalizer.client is None
    result = normalizer.process(artifact)
    assert [r["name"] for r in result["relations"]] == ["MADE_OF"]
    assert {e["name"]: e.get("semantic_type") for e in result["entities"]}["sắt"] == "Material"
    normalizer.close()


def test_closed_relation_is_not_renamed_by_an_alias_of_an_old_relation(tmp_path):
    from image_search.graph.offline.models import digest
    from image_search.graph.offline.normalize import IncrementalNormalizer

    old = {"id": digest(("relationship", "INCLUDES")), "name": "INCLUDES", "aliases": ["HAS_PART"]}

    class Catalog:
        def __init__(self):
            self.rows = {"entities": {}, "relations": {old["id"]: old}}
            self.vector_sources, self.embedded = [], 0

        def exact(self, kind, row):  # mimics alias matching: HAS_PART → INCLUDES
            if kind == "relations" and row["name"] == "HAS_PART":
                return old
            return self.rows[kind].get(row["id"])

        def embed(self, row):
            return [1.0]

        def embed_many(self, rows):
            return [[1.0] for _ in rows]

        def store(self, kind, row, vector=None):
            self.rows[kind][row["id"]] = {**self.rows[kind].get(row["id"], {}), **row}
            return self.rows[kind][row["id"]]

    class Part(FakeRules):
        facts = {"r1": ([["chợ", "HAS_PART", "cổng"]], {}), "r2": ([], {})}

    output, types = rule_output(GROUP, Part())
    normalizer = IncrementalNormalizer(
        Catalog(), Settings(_env_file=None, api_key=None), tmp_path, semantic=False
    )
    result = normalizer.process(build([{"input": GROUP, "output": output, "types": types}]))
    assert [r["name"] for r in result["relations"]] == ["HAS_PART"]
