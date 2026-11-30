from image_search.graph.offline.rules import extract, tidy


def words(*rows):
    """rows: (text, head, deprel, upos); ids are 1-based positions."""
    return [dict(id=i, text=t, head=h, deprel=d, upos=u) for i, (t, h, d, u) in enumerate(rows, 1)]


def facts(rows):
    return {(f.source, f.relation, f.target) for f in extract(words(*rows)).facts}


def test_attributes_and_case_markers_become_closed_relations():
    # "Nhân viên trong sở thú có cổng sắt trắng."
    result = facts(
        [
            ("Nhân viên", 0, "root", "NOUN"),
            ("trong", 3, "case", "ADP"),
            ("sở thú", 1, "nmod", "NOUN"),
            ("có", 3, "acl", "VERB"),
            ("cổng", 4, "obj", "NOUN"),
            ("sắt", 5, "compound", "NOUN"),
            ("trắng", 5, "amod", "ADJ"),
        ]
    )
    assert ("nhân viên", "LOCATED_IN", "sở thú") in result
    assert ("sở thú", "HAS_PART", "cổng") in result
    assert {("cổng", "MADE_OF", "sắt"), ("cổng", "HAS_COLOR", "trắng")} <= result


def test_nearest_verb_names_the_relation_and_subject_is_shared():
    # "Du khách mặc áo dài ngắm sông."
    result = facts(
        [
            ("Du khách", 2, "nsubj", "NOUN"),
            ("mặc", 0, "root", "VERB"),
            ("áo dài", 2, "obj", "NOUN"),
            ("ngắm", 2, "conj", "VERB"),
            ("sông", 4, "obj", "NOUN"),
        ]
    )
    assert ("du khách", "WEARS", "áo dài") in result
    assert ("du khách", "PARTICIPATES_IN", "sông") in result
    assert ("du khách", "WEARS", "sông") not in result


def test_material_argument_and_relational_nouns():
    # "Cổng xây bằng gạch với tháp canh phía trên."
    extraction = extract(
        words(
            ("Cổng", 0, "root", "NOUN"),
            ("xây", 1, "acl", "VERB"),
            ("bằng", 4, "case", "ADP"),
            ("gạch", 2, "obl", "NOUN"),
            ("với", 6, "case", "ADP"),
            ("tháp canh", 1, "nmod", "NOUN"),
            ("phía trên", 6, "nmod", "NOUN"),
        )
    )
    result = {(f.source, f.relation, f.target) for f in extraction.facts}
    assert ("cổng", "MADE_OF", "gạch") in result
    assert ("cổng", "HAS_PART", "tháp canh") in result
    assert "phía trên" not in extraction.entities
    # Attribute values never own other entities.
    assert not any(f.source == "gạch" for f in extraction.facts)


def test_final_punctuation_is_separated_but_abbreviations_kept():
    assert tidy("Cổng chính TP.HCM có biển đỏ.") == "Cổng chính TP.HCM có biển đỏ ."
    assert tidy("A, B và C!") == "A , B và C !"


def test_wrappers_defer_to_the_following_noun_and_longest_head_wins():
    from image_search.graph.offline.rules import entity_type

    assert entity_type("hệ thống cây xanh") == "Plant"
    assert entity_type("hai tháp") == "PlacePart"
    assert entity_type("nhóm học sinh") == "Person"
    assert entity_type("hàng cây") == "Plant"  # a head, not the wrapper "hàng"
    assert entity_type("dự án Vinhomes") == "Concept"


def test_hybrid_schema_is_closed_and_ungrounded_facts_are_dropped():
    from image_search.graph.offline.hybrid import (
        RELATIONS,
        TYPES,
        added_facts,
        batches,
        output_schema,
    )

    fact = output_schema()["properties"]["records"]["items"]["properties"]["facts"]["items"]
    assert fact["properties"]["relation"]["enum"] == RELATIONS
    assert fact["properties"]["source_type"]["enum"] == TYPES and "HAS_COLOR" in RELATIONS
    records = [
        dict(record_id=f"r{i}", entity_id="s1" if i < 9 else "s2", entity_name="Chợ", mo_ta="")
        for i in range(10)
    ]
    groups = batches(records, {"r1": [["cổng", "HAS_COLOR", "trắng"]]})
    assert [len(g["records"]) for g in groups] == [8, 1, 1]  # per place, 8 per request
    record = dict(record_id="r1", entity_name="Chợ Đầm", caption="Cổng sắt trắng của chợ.")
    result = {
        "input": {"records": [record]},
        "output": {
            "records": [
                {
                    "record_id": "r1",
                    "facts": [
                        dict(source="cổng", relation="MADE_OF", target="sắt"),
                        dict(source="cổng", relation="HAS_COLOR", target="đỏ"),  # not in text
                    ],
                }
            ]
        },
    }
    kept, dropped = added_facts([result, {"input": {}, "error": "x"}])
    assert [f["target"] for _, f in kept] == ["sắt"]
    assert [f["target"] for _, f in dropped] == ["đỏ"]


def test_names_drop_counts_and_join_only_adjacent_words():
    # "Một chiếc xe khách" and "số 81 biển hiệu": counts/numbers are not part of names.
    result = extract(
        words(
            ("Một", 3, "nummod", "NUM"),
            ("chiếc", 3, "clf", "NOUN"),
            ("xe khách", 0, "root", "NOUN"),
            ("81", 5, "nummod", "NUM"),
            ("biển hiệu", 3, "nmod", "NOUN"),
        )
    )
    assert "xe khách" in result.entities and "biển hiệu" in result.entities
    assert not any(name.startswith(("một", "81")) for name in result.entities)
