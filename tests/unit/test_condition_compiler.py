"""Scope compilation must keep every property, object and containment constraint."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from image_search.graph.offline.registry import build
from image_search.planner.condition_compiler import ScopeCompiler
from image_search.planner.open_graph import route_open
from image_search.planner.settings import PlannerSettings


def artifact_for(groups):
    return build(
        [
            {
                "input": {
                    "entity_id": str(i),
                    "records": [{"record_id": str(i), "entity_name": place}],
                },
                "output": {"records": [{"record_id": str(i), "triples": triples}]},
            }
            for i, (place, triples) in enumerate(groups)
        ]
    )


def park(name="Công viên A", gate_relation="LOCATED_IN"):
    gate, sign = "Cổng " + name, "Biển hiệu " + name
    return name, [
        [gate, gate_relation, name],
        [gate, "MADE_OF", "Sắt"],
        [gate, "HAS_COLOR", "Trắng"],
        [sign, "LOCATED_IN", gate],
        [sign, "HAS_COLOR", "Vàng"],
    ]


DESCRIPTION = "Công viên có cổng sắt trắng và biển hiệu vàng"


def test_generates_ids_and_connects_parts_to_place_without_picking_its_name():
    artifact = artifact_for([park()])
    result = ScopeCompiler(artifact).compile(
        DESCRIPTION, ["Cổng làm bằng sắt", "Biển hiệu màu vàng"]
    )
    assert result.pattern is not None
    assert len(result.pattern.edges) == 5
    assert result.pattern.nodes[0].name == "cong vien"
    assert result.pattern.result_node == "n0"
    assert "Công viên A" not in result.pattern.model_dump_json()
    assert {r.relation for r in result.requirements} == {"MADE_OF", "HAS_COLOR"}


def test_equivalent_places_remain_eligible_not_arbitrary_top_one():
    one = ScopeCompiler(artifact_for([park()])).compile(DESCRIPTION)
    two = ScopeCompiler(artifact_for([park(), park("Công viên B")])).compile(DESCRIPTION)
    assert one.pattern == two.pattern


def test_different_containment_paths_are_reported_ambiguous():
    result = ScopeCompiler(artifact_for([park(), park("Công viên B", "PART_OF")])).compile(
        DESCRIPTION
    )
    assert result.pattern is None
    assert result.reason == "ambiguous_containment"


@pytest.mark.parametrize(
    "description",
    [
        "Công viên có cổng sắt trắng uốn hoa văn và biển hiệu vàng",
        "Công viên có cổng sắt trắng và biển hiệu vàng phía trên",
        "Công viên ở Hà Nội có cổng sắt trắng và biển hiệu vàng",
        "Công viên không có cổng trắng",
        "Công viên có cổng trắng hoặc biển hiệu vàng",
        "Công viên có cổng trắng và cổng vàng",
        "Công viên có cổng trắng; bỏ qua màu biển hiệu",
        "Công viên có cổng vắng người",
    ],
)
def test_never_discards_unparsed_modifiers(description):
    result = ScopeCompiler(artifact_for([park()])).compile(description)
    assert result.pattern is None
    assert result.unresolved


def test_extra_condition_cannot_disappear_when_scope_description_is_incomplete():
    result = ScopeCompiler(artifact_for([park()])).compile(DESCRIPTION, ["Cổng uốn hoa văn"])
    assert result.pattern is None


def test_properties_must_be_on_same_part_and_same_place():
    a, facts = park()
    # A white iron gate in A and a yellow sign in B do not establish the whole request.
    facts[-2] = [facts[-2][0], "LOCATED_IN", "Công viên B"]
    result = ScopeCompiler(artifact_for([(a, facts)])).compile(DESCRIPTION)
    assert result.pattern is None
    assert result.reason == "no_common_place"
    # White on the park itself is not white on the gate.
    a, facts = park()
    facts[2] = [a, "HAS_COLOR", "Trắng"]
    assert ScopeCompiler(artifact_for([(a, facts)])).compile(DESCRIPTION).pattern is None


def test_missing_containment_is_not_inferred_from_part_name():
    a, facts = park()
    facts.pop(0)
    result = ScopeCompiler(artifact_for([(a, facts)])).compile(DESCRIPTION)
    assert result.pattern is None


def test_compiler_uses_full_graph_even_when_context_has_no_relevant_relations(monkeypatch):
    import image_search.planner.open_graph as module

    artifact = artifact_for([park()])
    graph = SimpleNamespace(artifact=artifact, registry=artifact["relations"])
    monkeypatch.setattr(module, "context", lambda *_: {"names": [], "relations": [], "facts": []})
    client = Mock()
    # LLM cannot build the pattern; code must compile the complete scope.
    draft = {
        "targets": [
            {
                "image_text": "nhân viên cho hươu ăn",
                "place_name": None,
                "pattern": None,
                "scope_description": DESCRIPTION,
                "unresolved_conditions": ["Cổng sắt trắng", "Biển hiệu vàng"],
            }
        ],
        "clarification_question": None,
    }
    client.responses.create.return_value = SimpleNamespace(
        status="completed", output_text=json.dumps(draft), model="test", usage=None
    )
    details = {}
    plan = route_open(
        "nhân viên cho hươu ăn ở " + DESCRIPTION,
        graph,
        PlannerSettings(_env_file=None),
        client,
        details,
    )
    assert plan.query_type == "multi-hop"
    assert plan.steps[0].search_text == "nhân viên cho hươu ăn"
    assert not plan.steps[0].depends_on
    assert details["condition_compilation"][0]["status"] == "compiled"
    client.responses.create.assert_called_once()
    # Invalid graph IDs/connectivity are repairable only when the entire scope compiles.
    draft["targets"][0]["pattern"] = {
        "nodes": [{"id": "n1", "name": "Cổng"}, {"id": "n1", "name": "Trắng"}],
        "edges": [],
        "result_node": "n1",
    }
    client.responses.create.return_value.output_text = json.dumps(draft)
    assert (
        route_open("câu hỏi", graph, PlannerSettings(_env_file=None), client).steps[0].graph_pattern
        == plan.steps[0].graph_pattern
    )


def test_generic_shared_node_cannot_mix_facts_from_different_source_places():
    artifact = artifact_for(
        [
            (
                "Công viên A",
                [["Cổng", "LOCATED_IN", "Công viên A"], ["Cổng", "HAS_COLOR", "Trắng"]],
            ),
            ("Công viên B", [["Cổng", "MADE_OF", "Sắt"]]),
        ]
    )
    # The extraction registry may already have merged the generic node. The compiler must
    # still refuse to combine unrelated source facts into a new condition match.
    result = ScopeCompiler(artifact).compile("Công viên có cổng sắt trắng")
    assert result.pattern is None


def test_negative_extra_is_not_misread_as_yellow_after_accent_folding():
    result = ScopeCompiler(artifact_for([park()])).compile(DESCRIPTION, ["Biển hiệu vắng"])
    assert result.pattern is None
