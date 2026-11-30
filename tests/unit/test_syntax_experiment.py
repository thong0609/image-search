from image_search.planner.syntax_experiment import attach, dependency_path, phrase_head


def words():
    return [
        {"id": 1, "text": "cổng", "head": 0},
        {"id": 2, "text": "trắng", "head": 1},
        {"id": 3, "text": "biển hiệu", "head": 1},
        {"id": 4, "text": "vàng", "head": 3},
    ]


def test_modifier_follows_its_syntax_owner_instead_of_nearest_word():
    assert attach(words(), "vàng", ["cổng", "biển hiệu"]) == "biển hiệu"
    assert attach(words(), "trắng", ["cổng", "biển hiệu"]) == "cổng"
    assert dependency_path(words(), 2, 4) == [2, 1, 3, 4]


def test_ambiguous_mentions_are_not_silently_linked():
    data = words() + [{"id": 5, "text": "cổng", "head": 0}]
    assert phrase_head(data, "cổng") is None
    assert phrase_head(data, "không có") is None
    assert dependency_path(data, 1, 5) == []


def test_schema_paths_keeps_ambiguity_and_direction_without_inventing_semantics():
    from image_search.planner.syntax_experiment import schema_paths

    schema = [
        ("Sign", "PART_OF", "Gate"),
        ("Gate", "PART_OF", "Place"),
        ("Sign", "LOCATED_IN", "Place"),
    ]
    assert len(schema_paths(schema, "Sign", "Place")) == 2
    assert schema_paths(schema, "Place", "Sign") == []
    assert len(schema_paths(schema, "Sign", "Place", max_hops=1)) == 1


def test_diacritics_keep_gate_distinct_from_park():
    data = [
        {"id": 1, "text": "công viên", "head": 0},
        {"id": 2, "text": "cổng", "head": 1},
        {"id": 3, "text": "trắng", "head": 2},
    ]
    assert phrase_head(data, "cổng") == 2
    assert attach(data, "trắng", ["cổng"]) == "cổng"
