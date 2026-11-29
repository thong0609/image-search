"""Bounded relation reasoning uses one scoped retrieval and no global fill."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from image_search.graph.activation import combine
from image_search.graph.offline.registry import build
from image_search.graph.pattern import GraphPattern
from image_search.planner.schemas import QueryPlan, Step
from image_search.retrieval.listing import search_list


def pattern():
    return GraphPattern.model_validate(
        {
            "nodes": [
                {"id": "n0", "name": None},
                {"id": "n1", "name": "Mặt tiền", "match": "prefix"},
                {"id": "n2", "name": "Đỏ"},
            ],
            "edges": [
                {"source": "n1", "relation": "PART_OF", "target": "n0"},
                {"source": "n1", "relation": "HAS_COLOR", "target": "n2"},
            ],
            "result_node": "n0",
        }
    )


def test_pattern_rejects_disconnected_nodes_and_injected_variable_names():
    p = pattern().model_dump()
    p["nodes"].append({"id": "n3", "name": "Không liên quan"})
    with pytest.raises(ValueError):
        GraphPattern.model_validate(p)
    p = pattern().model_dump()
    p["nodes"][0]["id"] = "n0) DETACH DELETE n"
    with pytest.raises(ValueError):
        GraphPattern.model_validate(p)


def make_plan():
    step = Step(
        id="s1",
        target_id="t1",
        action="retrieve_images",
        search_text="bên trong",
        entity_mention=None,
        conditions=[],
        count=None,
        depends_on=[],
        graph_pattern=pattern(),
    )
    plan = QueryPlan(
        query_type="multi-hop", needs_clarification=False, clarification_question=None, steps=[step]
    )
    assert len(plan.steps) == 1
    return plan


def test_graph_constrained_results_never_filled_with_unrelated_images():
    plan = make_plan()
    engine = Mock()
    engine.settings = SimpleNamespace(list_size=20, top_k=100)
    engine.execute.return_value = {
        "status": "unresolved",
        "groups": [
            {
                "target_id": "t1",
                "status": "no_graph_match",
                "candidates": [],
                "results": [],
                "verification_status": "no_graph_match",
            }
        ],
        "trace": [],
    }
    result = search_list(engine, None, "bên trong nơi mặt tiền đỏ", plan, "keyword")
    assert result["groups"][0]["results"] == []
    engine.search.assert_not_called()


def test_combining_replacement_discards_old_facts_and_preserves_other_records():
    def response(rid, place, color):
        return {
            "input": {"entity_id": place, "records": [{"record_id": rid, "entity_name": place}]},
            "output": {"records": [{"record_id": rid, "triples": [[place, "HAS_COLOR", color]]}]},
        }

    old = build([response("a", "A", "Đỏ"), response("b", "B", "Xanh")])
    new = build([response("a", "A", "Vàng")])
    records = [{"record_id": "a", "entity_id": "A"}, {"record_id": "b", "entity_id": "B"}]
    merged = combine(old, new, records)
    assert len(merged["facts"]) == 2
    assert "Đỏ" not in {e["name"] for e in merged["entities"]}
    assert "Xanh" in {e["name"] for e in merged["entities"]}


def test_multihop_compiles_without_retrieval_dependencies():
    assert len(make_plan().steps) == 1


def test_open_planner_emits_one_step_and_checks_relations():
    import json
    from unittest.mock import Mock

    from image_search.graph.offline.registry import build
    from image_search.planner.open_graph import route_open
    from image_search.planner.settings import PlannerSettings

    artifact = build(
        [
            {
                "input": {
                    "entity_id": "A",
                    "records": [{"record_id": "r", "entity_name": "Nơi A"}],
                },
                "output": {
                    "records": [
                        {
                            "record_id": "r",
                            "triples": [
                                ["Mặt tiền A", "PART_OF", "Nơi A"],
                                ["Mặt tiền A", "HAS_COLOR", "Đỏ"],
                            ],
                        }
                    ]
                },
            }
        ]
    )
    graph = SimpleNamespace(artifact=artifact, registry=artifact["relations"])
    draft = {
        "targets": [
            {"image_text": "bên trong", "place_name": None, "pattern": pattern().model_dump()}
        ],
        "clarification_question": None,
    }
    client = Mock()
    client.responses.create.return_value = SimpleNamespace(
        status="completed", output_text=json.dumps(draft)
    )
    plan = route_open(
        "bên trong nơi có mặt tiền đỏ", graph, PlannerSettings(_env_file=None), client
    )
    assert plan.query_type == "multi-hop"
    assert len(plan.steps) == 1
    assert plan.steps[0].depends_on == []
    assert client.responses.create.call_count == 1
    draft["targets"][0]["pattern"]["edges"][0]["relation"] = "INVENTED"
    client.responses.create.return_value.output_text = json.dumps(draft)
    with pytest.raises(ValueError, match="registry"):
        route_open("bên trong", graph, PlannerSettings(_env_file=None), client)


def test_context_includes_connected_facts_and_is_bounded():
    from image_search.planner.graph_context import context

    artifact = build(
        [
            {
                "input": {
                    "entity_id": "A",
                    "records": [{"record_id": "r", "entity_name": "Nơi A"}],
                },
                "output": {
                    "records": [
                        {
                            "record_id": "r",
                            "triples": [
                                ["Cổng nơi A", "LOCATED_IN", "Nơi A"],
                                ["Cổng nơi A", "HAS_COLOR", "Trắng"],
                                ["Biển hiệu", "LOCATED_IN", "Cổng nơi A"],
                                ["Biển hiệu", "HAS_COLOR", "Vàng"],
                            ],
                        }
                    ]
                },
            }
        ]
    )
    graph = SimpleNamespace(artifact=artifact, registry=artifact["relations"])
    result = context("cổng trắng biển hiệu vàng", graph)
    assert ["Cổng nơi A", "LOCATED_IN", "Nơi A"] in result["facts"]
    assert ["Biển hiệu", "HAS_COLOR", "Vàng"] in result["facts"]
    assert len(result["facts"]) <= 64
    assert result == context("cổng trắng biển hiệu vàng", graph)


@pytest.mark.parametrize("missing", [[], ["cổng màu trắng"]])
def test_unresolved_scope_cannot_silently_become_plain_search(missing):
    import json

    from image_search.planner.open_graph import route_open
    from image_search.planner.settings import PlannerSettings

    graph = SimpleNamespace(
        artifact={"entities": [], "relations": [], "facts": [], "sources": []}, registry=[]
    )
    client = Mock()
    client.responses.create.return_value = SimpleNamespace(
        status="completed",
        output_text=json.dumps(
            {
                "targets": [
                    {
                        "image_text": "nhân viên cho hươu ăn",
                        "place_name": None,
                        "pattern": None,
                        "scope_description": "công viên có cổng trắng",
                        "unresolved_conditions": missing,
                    }
                ],
                "clarification_question": None,
            }
        ),
    )
    with pytest.raises(ValueError, match="điều kiện nơi"):
        route_open("nhân viên ở nơi có cổng trắng", graph, PlannerSettings(_env_file=None), client)
