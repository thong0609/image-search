import pytest

from image_search.planner.paper.mapping import validate_pair
from image_search.planner.paper.query import Condition, Node, Query

SCHEMA = {
    "types": {"Person": ["name", "phone"], "Course": ["name", "credits"], "Room": ["name"]},
    "signatures": [("Person", "TEACHES", "Course"), ("Course", "TAUGHT_AT", "Room")],
}


def entry(kind, owner, prop=None):
    return dict(kind=kind, owner=owner, property=prop)


@pytest.mark.parametrize(
    "left,right,relations,expected",
    [
        (entry("type", "Person"), entry("property", "Person", "phone"), set(), True),
        (entry("property", "Person", "name"), entry("property", "Person", "phone"), set(), True),
        (entry("type", "Person"), entry("type", "Course"), {"TEACHES"}, True),
        (entry("property", "Person", "phone"), entry("type", "Course"), {"TEACHES"}, True),
        (
            entry("property", "Person", "phone"),
            entry("property", "Course", "name"),
            {"TEACHES"},
            True,
        ),
        (entry("property", "Person", "credits"), entry("type", "Course"), {"TEACHES"}, False),
        (entry("type", "Person"), entry("type", "Course"), {"SUPERVISES"}, False),
    ],
)
def test_five_schema_pair_categories_and_semantic_rejection(left, right, relations, expected):
    assert bool(validate_pair(SCHEMA, [left], [right], relations)) is expected


def query(intent="list"):
    return Query(
        {"p": Node("p", "Person", {0}), "c": Node("c", "Course", {1})},
        [("p", "TEACHES", "c")],
        [Condition("c", "name", "=", "O'Reilly")],
        [("p", "name"), ("p", "phone")],
        intent,
    )


def test_refinement_and_parameterization_preserve_all_return_properties():
    q = query()
    q.edges *= 2
    q.conditions *= 2
    cypher, params = q.compile(SCHEMA, "g", [0, 1])
    assert cypher.count(":`TEACHES`") == 1
    assert cypher.count(" = $") == 1
    assert "O'Reilly" not in cypher and "O'Reilly" in params.values()
    assert "AS answer0" in cypher and "AS answer1" in cypher


@pytest.mark.parametrize(
    "intent,expected", [("count", "count(DISTINCT"), ("boolean", "count(*) > 0")]
)
def test_question_classification_changes_return(intent, expected):
    assert expected in query(intent).compile(SCHEMA, "g", [0, 1])[0]


def test_missing_entity_or_return_variable_is_invalid():
    with pytest.raises(ValueError):
        query().compile(SCHEMA, "g", [0, 1, 2])
    q = query()
    q.returns = [("missing", "name")]
    with pytest.raises(ValueError):
        q.compile(SCHEMA, "g", [0, 1])


def test_implicit_intermediate_schema_node_is_retained():
    pairs = validate_pair(SCHEMA, [entry("type", "Person")], [entry("type", "Room")], {"TEACHES"})
    assert len(pairs) == 1 and len(pairs[0][2]) == 2


def test_comparison_and_aggregation():
    q = Query(
        {"c": Node("c", "Course", {0})},
        [],
        [Condition("c", "credits", ">", 5)],
        [("c", "credits")],
        "avg",
    )
    cypher, params = q.compile(SCHEMA, "g", [0])
    assert "avg(" in cypher and " > $" in cypher and 5 in params.values()
