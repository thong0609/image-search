from unittest.mock import Mock

import pytest

from image_search.graph.offline.semantic import identifier, materialize


@pytest.mark.parametrize("value", ["HAS_COLOR` DELETE n", "", "OFFLINE_FACT", "1Color", None])
def test_invalid_schema_identifier_is_rejected(value):
    with pytest.raises(ValueError):
        identifier(value)


def test_registry_and_type_validation_precede_mutations():
    tx = Mock()
    tx.run.side_effect = [[{"id": "a", "kind": "Place"}], [{"id": "p", "name": "BAD`TYPE"}]]
    with pytest.raises(ValueError):
        materialize(tx, "g")
    assert all("SET " not in c.args[0] for c in tx.run.call_args_list)


def test_materialization_keeps_record_union_and_uses_real_type():
    tx = Mock()
    zero = Mock()
    zero.single.return_value = {"n": 0}
    edge = Mock()
    edge.single.return_value = {"n": 1}
    tx.run.side_effect = [
        [{"id": "a", "kind": "Place"}],
        [{"id": "p", "name": "HAS_COLOR"}],
        zero,
        Mock(),
        edge,
        Mock(),
    ]
    report = materialize(tx, "g")
    assert report["converted_facts"] == 1
    queries = [c.args[0] for c in tx.run.call_args_list]
    assert any("SET n:`Place`" in q for q in queries)
    assert any("[new:`HAS_COLOR`" in q and "record_ids=evidence" in q for q in queries)
