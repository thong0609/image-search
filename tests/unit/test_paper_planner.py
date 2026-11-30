from types import SimpleNamespace

import pytest

from image_search.planner.paper.dependency import MemoryDependencyGraph
from image_search.planner.paper.mapping import resolve
from image_search.planner.paper.planner import PaperPlanner
from image_search.planner.paper.query import Node, Query
from image_search.planner.paper.resources import normalize

SCHEMA = {
    "types": {
        t: ["name", "name_keys", "source_scopes"]
        for t in ["PlacePart", "Color", "Place", "Object", "SceneElement", "Person"]
    },
    "signatures": [
        ("PlacePart", "HAS_COLOR", "Color"),
        ("PlacePart", "HAS_ROOF_COLOR", "Color"),
        ("PlacePart", "LOCATED_IN", "Place"),
        ("PlacePart", "NEXT_TO", "Place"),
        ("Person", "LOCATED_IN", "Place"),
    ],
}


def value(literal, owner):
    return dict(literal=literal, kind="value", owner=owner, property="name_keys", value=literal)


DICTIONARY = [
    value("cổng", "PlacePart"),
    value("trắng", "Color"),
    value("hà nội", "Place"),
    value("ảnh", "Object"),
    value("bầu trời", "SceneElement"),
    value("người", "Person"),
    dict(literal="ở", kind="relation", owner="LOCATED_IN", property=None, value=None),
]


class Resources:
    generation = "g"

    def load_dictionary(self):
        return DICTIONARY


def parser(*rows):
    """rows: (text, head, deprel, upos); ids are 1-based positions."""
    words = [
        SimpleNamespace(id=i, text=t, head=h, deprel=d, upos=u)
        for i, (t, h, d, u) in enumerate(rows, 1)
    ]
    return lambda _text: SimpleNamespace(sentences=[SimpleNamespace(words=words)])


def planner(*rows):
    return PaperPlanner(Resources(), SCHEMA, parser(*rows), dependency=MemoryDependencyGraph)


GATE = [
    ("Tìm", 0, "root", "VERB"),
    ("ảnh", 1, "obj", "NOUN"),
    ("cổng", 2, "nmod", "NOUN"),
    ("trắng", 3, "amod", "ADJ"),
    ("ở", 6, "case", "ADP"),
    ("Hà Nội", 3, "nmod", "PROPN"),
]


def test_image_request_compiles_case_marker_and_implicit_attribute_relations():
    compiled, trace = planner(*GATE).plan("Tìm ảnh cổng trắng ở Hà Nội")
    assert trace["mode"] == "compiled", trace["errors"] + trace["dropped"]
    cypher, params = compiled
    texts = [m["text"] for m in trace["stages"]["extraction"]["entities"]]
    assert "ảnh" not in texts  # request/image words are not entities
    assert trace["stages"]["targets"] == [texts.index("cổng")]
    # Same-shape relations merge into one alternative; the case marker selects LOCATED_IN.
    assert "[:`HAS_COLOR`|`HAS_ROOF_COLOR`]" in cypher
    assert "`LOCATED_IN`" in cypher and "NEXT_TO" not in cypher
    assert "source_scopes` AS answer0" in cypher
    assert {"cổng", "trắng", "hà nội"} <= set(params.values())


def test_unvalidated_mention_is_dropped_not_whole_query():
    rows = [*GATE, ("và", 8, "cc", "CCONJ"), ("bầu trời", 3, "conj", "NOUN")]
    compiled, trace = planner(*rows).plan("Tìm ảnh cổng trắng ở Hà Nội và bầu trời")
    assert compiled is not None and trace["mode"] == "partial"
    assert "mention:bầu trời" in trace["dropped"]


def test_unknown_words_are_residual_text_not_errors():
    rows = [*GATE, ("cổ kính", 3, "amod", "ADJ")]
    compiled, trace = planner(*rows).plan("Tìm ảnh cổng trắng ở Hà Nội cổ kính")
    assert compiled is not None
    assert trace["stages"]["residual"] == ["cổ kính"]


def test_final_khong_is_a_yes_no_particle():
    rows = [
        ("Có", 0, "root", "VERB"),
        ("hình", 1, "obj", "NOUN"),
        ("cổng", 2, "nmod", "NOUN"),
        ("trắng", 3, "amod", "ADJ"),
        ("không", 1, "advmod", "ADV"),
        ("?", 1, "punct", "PUNCT"),
    ]
    compiled, trace = planner(*rows).plan("Có hình cổng trắng không?")
    assert compiled is not None, trace["errors"]
    assert trace["stages"]["request"]["yes_no"] is True


def test_negation_inside_the_query_is_not_compiled():
    rows = [
        ("Tìm", 0, "root", "VERB"),
        ("ảnh", 1, "obj", "NOUN"),
        ("cổng", 2, "nmod", "NOUN"),
        ("không", 5, "advmod", "ADV"),
        ("có", 3, "acl", "VERB"),
        ("người", 5, "obj", "NOUN"),
    ]
    compiled, trace = planner(*rows).plan("Tìm ảnh cổng không có người")
    assert compiled is None
    assert trace["errors"][0].startswith("logical_operator")


def test_multiword_entity_split_by_tokenizer_keeps_one_head():
    rows = [
        ("Tìm", 0, "root", "VERB"),
        ("ảnh", 1, "obj", "NOUN"),
        ("bầu", 2, "nmod", "NOUN"),
        ("trời", 3, "compound", "NOUN"),
    ]
    p = planner(*rows)
    words = p.parse("")
    hits = p.extract(words, excluded={1, 2})
    assert [(h["text"], h["head"]) for h in hits] == [("bầu trời", 3)]


@pytest.mark.parametrize("old,new", [("Hoà Bình", "Hòa Bình"), ("thuý", "thúy"), ("khoẻ", "khỏe")])
def test_tone_placement_variants_normalize_equally(old, new):
    assert normalize(old) == normalize(new)
    assert normalize("quý") == "quý"


def test_different_type_interpretations_remain_ambiguous():
    a = dict(kind="value", owner="PlacePart")
    b = dict(kind="value", owner="Person")
    c = dict(kind="value", owner="Place")
    options = [
        (a, c, [("PlacePart", "LOCATED_IN", "Place", False)]),
        (b, c, [("Person", "LOCATED_IN", "Place", False)]),
    ]
    assert resolve(options, {"LOCATED_IN"}) is None
    # A relation named in the query beats one that was not.
    options = [
        (a, c, [("PlacePart", "LOCATED_IN", "Place", False)]),
        (a, c, [("PlacePart", "NEXT_TO", "Place", False)]),
    ]
    assert resolve(options, {"LOCATED_IN"})[2][0][1] == "LOCATED_IN"


def test_relation_alternative_keeps_only_schema_valid_members():
    q = Query(
        {"a": Node("a", "PlacePart", {0}), "b": Node("b", "Color", {1})},
        [("a", "HAS_COLOR|LOCATED_IN", "b")],
        [],
        [("a", "source_scopes")],
    )
    cypher, _ = q.compile(SCHEMA, "g", [0, 1])
    assert "[:`HAS_COLOR`]" in cypher


def test_query_without_diacritics_matches_folded_literals():
    rows = [
        ("Tim", 0, "root", "VERB"),
        ("anh", 1, "obj", "NOUN"),
        ("cong", 2, "nmod", "NOUN"),
        ("trang", 3, "amod", "ADJ"),
        ("o", 6, "case", "ADP"),
        ("Ha Noi", 3, "nmod", "PROPN"),
    ]
    compiled, trace = planner(*rows).plan("Tim anh cong trang o Ha Noi")
    assert trace["mode"] == "compiled", trace["errors"] + trace["dropped"]
    assert "ảnh" not in [m["text"] for m in trace["stages"]["extraction"]["entities"]]


def test_attribute_value_is_not_chosen_as_image_target():
    rows = [
        ("Tìm", 0, "root", "VERB"),
        ("ảnh", 1, "obj", "NOUN"),
        ("trắng", 2, "amod", "ADJ"),
        ("cổng", 2, "nmod", "NOUN"),
    ]
    _, trace = planner(*rows).plan("Tìm ảnh trắng cổng")
    texts = [m["text"] for m in trace["stages"]["extraction"]["entities"]]
    assert [texts[i] for i in trace["stages"]["targets"]] == ["cổng"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("HAS_SIGN_COLOR", "HAS_COLOR"),
        ("HAS_ROOF_MATERIAL", "MADE_OF"),
        ("LOCATED_IN_FRONT_OF", "IN_FRONT_OF"),
        ("LOCATED_IN", "LOCATED_IN"),
        ("PARKED_ON", "PARKED_AT"),
        ("TRAVELS_ON", "MOVES_ON"),
        ("SITUATED_AMID", "SURROUNDS"),
        ("INCLUDES", "HAS_PART"),
        ("ARRANGED_NEATLY", None),
    ],
)
def test_raw_predicates_map_to_reviewed_groups(raw, expected):
    from image_search.planner.paper.relations import group, relation_literals

    assert group(raw) == expected
    assert bool(relation_literals(raw)) is (expected is not None)


def test_shared_name_prefix_becomes_class_literal_with_majority_type():
    from image_search.planner.paper.resources import class_literals

    names = ["cổng chào", "cổng vòm", "cổng tam quan", "cổng soát vé"]
    entries = [value(n, "PlacePart") for n in names] + [value("cổng làng", "Place")]
    entries.append(value("cổng", "PlacePart"))
    result = class_literals(entries)
    classes = [e for e in result if e.get("match") == "prefix"]
    assert [(e["literal"], e["owner"], e["value"]) for e in classes] == [
        ("cổng", "PlacePart", "cong")
    ]
    # The exact "cổng" entry of the same type is subsumed by the prefix entry.
    assert not [e for e in result if e["literal"] == "cổng" and "match" not in e]


def test_prefix_condition_and_record_level_scope_queries():
    from image_search.planner.paper.query import Condition

    q = Query(
        {"a": Node("a", "PlacePart", {0}), "b": Node("b", "Color", {1})},
        [("a", "HAS_COLOR", "b")],
        [
            Condition("a", "name_keys", "prefix", "cong"),
            Condition("b", "name_keys", "member", "trang"),
        ],
        [("a", "source_scopes")],
    )
    cypher, _ = q.compile(SCHEMA, "g", [0, 1])
    assert "STARTS WITH ($v1 + ' ')" in cypher
    queries = q.scope_queries(SCHEMA, "g")
    assert len(queries) == 2 and all("HAS_COLOR" not in c for c, _ in queries)
    assert queries[1][1] == {"generation": "g", "v0": "trang"}


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Cửa hàng Canifa Cầu Giấy", "Place"),  # longest head beats "cửa"
        ("Sân bay Cam Ranh", "Place"),
        ("Lớn", "Dimension"),
        ("Khách sạn Rex", "Place"),
        ("Các tảng đá", "Object"),
        ("Lào Cai", "GeographicArea"),
        ("Đường Trần Duy Hưng", None),  # no rule: stored label is kept
    ],
)
def test_reviewed_type_rules(name, expected):
    from image_search.planner.paper.types import corrected_type

    found = corrected_type(name)
    assert (found[0] if found else None) == expected


def test_type_overlay_lists_only_disagreements_and_cypher_matches_by_id():
    from image_search.planner.paper.query import node_pattern
    from image_search.planner.paper.types import type_overlay

    changes = type_overlay(
        [
            dict(id="a", name="Sân bay Cam Ranh", type="PlacePart"),
            dict(id="b", name="Sân bay Vinh", type="Place"),
            dict(id="c", name="Cổng chào", type="PlacePart"),
        ]
    )
    assert changes == {"a": ("PlacePart", "Place", "head:sân bay")}
    schema = {"overlay": {"Place": {"in": ["a"], "out": []}}}
    params = {}
    segment, clause = node_pattern("n0", "Place", schema, params)
    assert segment.startswith("(n0:OfflineEntity") and "n0.id IN $in0" in clause
    assert params == {"in0": ["a"], "out0": []}
    assert node_pattern("n1", "Color", schema, {})[1] is None


def test_gazetteer_links_provinces_aliases_and_data_districts():
    from image_search.planner.paper.places import Gazetteer

    places = Gazetteer(
        {
            "s1": ["Cửa khẩu quốc tế Hữu Nghị (Lạng Sơn)"],
            "s2": ["Canifa 24 Hoàng Quốc Việt (Cầu Giấy, Hà Nội)"],
            "s3": ["Bến xe Miền Tây Sài Gòn"],
            "s4": ["GUMAC 101 Tôn Dật Tiên (Quận 7, TP.HCM)"],
        }
    )

    def find(*tokens):
        words = [dict(id=i, norm=t) for i, t in enumerate(tokens, 1)]
        return [(m["key"], m["scopes"]) for m in places.mentions(words)]

    assert find("cửa khẩu", "ở", "lạng sơn") == [("Lạng Sơn", ["s1"])]
    assert find("cửa hàng", "cầu giấy") == [("cầu giấy", ["s2"])]
    assert find("ở", "tp", "hcm") == [("TP.HCM", ["s3", "s4"])]  # Sài Gòn is an alias
    assert find("quận", "7") == [("quận 7", ["s4"])]
    assert find("o", "lang", "son") == [("Lạng Sơn", ["s1"])]  # typed without diacritics


def test_place_tokens_are_not_graph_entities():
    from image_search.planner.paper.places import Gazetteer

    p = PaperPlanner(
        Resources(),
        SCHEMA,
        parser(*GATE),
        dependency=MemoryDependencyGraph,
        places=Gazetteer({"s1": ["Ga Hà Nội"]}),
    )
    _, trace = p.plan("Tìm ảnh cổng trắng ở Hà Nội")
    assert [loc["key"] for loc in trace["stages"]["locations"]] == ["Hà Nội"]
    assert "hà nội" not in [m["text"] for m in trace["stages"]["extraction"]["entities"]]


COURSES = {
    "types": {"Person": ["name"], "Course": ["name", "credits", "name_keys"]},
    "signatures": [("Person", "TEACHES", "Course")],
    "pronouns": {"Person": ["ai"]},
}


class CourseResources:
    generation = "g"

    def load_dictionary(self):
        return [
            dict(literal="ai", kind="pronoun", owner="Person", property=None, value=None),
            dict(literal="môn", kind="type", owner="Course", property=None, value=None),
            dict(
                literal="thống kê",
                kind="value",
                owner="Course",
                property="name_keys",
                value="thong ke",
            ),
            dict(
                literal="tín chỉ", kind="property", owner="Course", property="credits", value=None
            ),
            dict(literal="dạy", kind="relation", owner="TEACHES", property=None, value=None),
        ]


def course_planner(*rows):
    return PaperPlanner(CourseResources(), COURSES, parser(*rows), dependency=MemoryDependencyGraph)


def test_pronoun_is_the_target_and_default_return_is_name():
    rows = [
        ("Ai", 2, "nsubj", "PRON"),
        ("dạy", 0, "root", "VERB"),
        ("môn", 2, "obj", "NOUN"),
        ("thống kê", 3, "compound", "NOUN"),
    ]
    compiled, trace = course_planner(*rows).plan("Ai dạy môn thống kê")
    assert compiled is not None, trace["errors"] + trace["dropped"]
    cypher, _ = compiled
    assert "-[:`TEACHES`]->" in cypher
    assert "RETURN DISTINCT n0.`name` AS answer0" in cypher


def test_superlative_orders_by_the_property():
    rows = [
        ("Môn", 3, "nsubj", "NOUN"),
        ("nào", 1, "det", "DET"),
        ("có", 0, "root", "VERB"),
        ("tín chỉ", 3, "obj", "NOUN"),
        ("nhiều", 4, "amod", "ADJ"),
        ("nhất", 5, "advmod", "ADV"),
    ]
    compiled, trace = course_planner(*rows).plan("Môn nào có tín chỉ nhiều nhất")
    assert compiled is not None, trace["errors"] + trace["dropped"]
    assert compiled[0].endswith("ORDER BY answer1 DESC LIMIT 1")


def test_refinement_counts_removed_match_and_where():
    from image_search.planner.paper.query import Condition

    q = Query(
        {"p": Node("p", "Person", {0}), "c": Node("c", "Course", {1})},
        [("p", "TEACHES", "c")] * 2,
        [Condition("c", "name_keys", "member", "thong ke")],
        [("p", None)],
    )
    cypher, _ = q.compile(COURSES, "g", [0, 1])
    assert cypher.count("MATCH") == 1 and cypher.count("$v1 IN") == 1
    assert q.refinement == {"segments": 2, "removed_match": 1, "removed_where": 1}


def test_spelling_correction_completes_a_known_place_name():
    from image_search.planner.paper.places import Gazetteer

    rows = [*GATE[:4], ("ở", 6, "case", "ADP"), ("Lnạg Sơn", 3, "nmod", "PROPN")]
    p = PaperPlanner(
        Resources(),
        SCHEMA,
        parser(*rows),
        dependency=MemoryDependencyGraph,
        places=Gazetteer({"s1": ["Cửa khẩu quốc tế Hữu Nghị (Lạng Sơn)"]}),
    )
    _, trace = p.plan("Tìm ảnh cổng trắng ở Lnạg Sơn")
    assert trace["stages"]["spelling"] == [("lnạg", "lạng")]
    assert [loc["scopes"] for loc in trace["stages"]["locations"]] == [["s1"]]


def test_regex_code_matches_names_containing_it():
    class CodeResources(Resources):
        def load_dictionary(self):
            return [*DICTIONARY, value("gumac 549 ấp bắc", "Place")]

    rows = [("Tìm", 0, "root", "VERB"), ("ảnh", 1, "obj", "NOUN"), ("549", 2, "nmod", "NUM")]
    p = PaperPlanner(CodeResources(), SCHEMA, parser(*rows), dependency=MemoryDependencyGraph)
    hits = p.extract(p.parse(""), excluded={1, 2})
    assert [(h["text"], h["match"], h["candidates"][0]["match"]) for h in hits] == [
        ("549", "regex", "contains")
    ]


def test_paper_style_outcomes_against_gold():
    from image_search.planner.paper.evaluation import score, summarize

    gold = {
        "target": ["cổng"],
        "places": ["Hà Nội"],
        "triples": [["cổng", "HAS_COLOR", "trắng"], ["cổng", "LOCATED_IN", "chùa"]],
    }

    def trace(pairs, mode="partial", target="cổng sắt"):
        return {
            "mode": mode,
            "stages": {
                "extraction": {"entities": [{"text": target}]},
                "targets": [0],
                "selected_pairs": pairs,
                "locations": [{"key": "Hà Nội"}],
            },
        }

    good = dict(source="trắng", target="cổng sắt", groups=["HAS_COLOR"])
    contain = dict(source="chùa", target="cổng", groups=["HAS_PART"])  # compatible group
    wrong = dict(source="cổng", target="chùa", groups=["NEAR"])
    results = [
        score(trace([good, contain]), gold),
        score(trace([good, wrong]), gold),
        score(trace([good], mode="empty"), gold),
        score(trace([good], target="trắng"), gold),
    ]
    assert [r["outcome"] for r in results] == ["TP", "FP", "FN", "FP"]
    assert results[0]["found"] == 2 and results[0]["places_found"] == 1
    summary = summarize(results)
    assert summary["precision"] == 1 / 3 and summary["recall"] == 1 / 2


def test_opposite_directions_merge_into_one_undirected_edge():
    part = dict(kind="value", owner="PlacePart")
    place = dict(kind="value", owner="Place")
    options = [
        (part, place, [("PlacePart", "LOCATED_IN", "Place", False)]),
        (part, place, [("Place", "HAS_PART", "PlacePart", True)]),
    ]
    _, _, path = resolve(options, {"LOCATED_IN", "HAS_PART"})
    assert path[0][1] == "~HAS_PART|LOCATED_IN"
    schema = {
        "types": {"PlacePart": ["name_keys"], "Place": ["name_keys"]},
        "signatures": [("PlacePart", "LOCATED_IN", "Place"), ("Place", "HAS_PART", "PlacePart")],
    }
    q = Query(
        {"a": Node("a", "PlacePart", {0}), "b": Node("b", "Place", {1})},
        [("a", path[0][1], "b")],
        [],
        [("a", "name_keys")],
    )
    cypher, _ = q.compile(schema, "g", [0, 1])
    assert "-[:`HAS_PART`|`LOCATED_IN`]-(" in cypher and "]->" not in cypher
