from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, Mock

import pytest

from image_search.planner.heuristic import HeuristicPlanner, whole_word
from image_search.search import SearchService
from image_search.timing import capture, span


@pytest.fixture
def planner():
    return HeuristicPlanner(
        [
            {"entity_id": "a", "name": "Gumac", "aliases": ["GUMAC Store"]},
            {"entity_id": "b", "name": "Canifa", "aliases": []},
            {"entity_id": "c", "name": "Chợ A", "aliases": ["Chợ chung"]},
            {"entity_id": "d", "name": "Chợ B", "aliases": ["Chợ chung"]},
            {"entity_id": "e", "name": "Trắng và Xanh", "aliases": []},
        ]
    )


@pytest.mark.parametrize(
    "text,kind,count",
    [
        ("Tìm cho tôi hình ảnh bên trong của Gumac", "single", 1),
        ("Ảnh sân bóng có mái che", "single", 1),
        ("Ảnh Gumac và Canifa", "multi-target", 2),
        ("ảnh bên ngoài và bên trong Gumac", "multi-target", 2),
        ("ảnh Trắng và Xanh", "single", 1),
        ("ảnh GUMAC Store", "single", 1),
    ],
)
def test_supported_grammar_compiles_to_existing_plan(planner, text, kind, count):
    decision = planner.decide(text)
    assert decision.plan.query_type == kind
    assert len(decision.plan.steps) == count
    assert all(s.action == "retrieve_images" and not s.depends_on for s in decision.plan.steps)


def test_shared_scope_keeps_name_for_both_views(planner):
    steps = planner.decide("ảnh bên ngoài và bên trong Gumac").plan.steps
    assert [s.entity_mention for s in steps] == ["Gumac", "Gumac"]
    assert steps[0].search_text != steps[1].search_text


@pytest.mark.parametrize(
    "text",
    [
        "ảnh bên trong sân vận động có mái đỏ",
        "ảnh không thuộc Gumac",
        "ảnh không có người",
        "ảnh Gumac ở Hà Nội",
        "ảnh Gumac gần Canifa",
        "ảnh của nơi vừa rồi",
        "ảnh đẹp nhất",
        "ảnh Chợ chung",
        "ảnh Gumacc",
        "ảnh Gumac và Canifa ở Hà Nội",
        "ảnh tòa nhà màu trắng và xanh",
        "ảnh bên trong nơi có mái đỏ",
        "ảnh bên trong cửa hàng chưa biết",
        "",
    ],
)
def test_uncertain_or_complex_query_falls_back_without_losing_conditions(planner, text):
    assert planner.decide(text).plan is None


def test_local_plan_does_not_call_llm(tmp_path, monkeypatch, planner):
    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_LOCAL_MODE", "heuristic")
    service = SearchService(tmp_path)
    service.load = Mock()
    service.local_planner = planner
    monkeypatch.setattr("image_search.planner.router.make_client", Mock(side_effect=AssertionError))
    diagnostics = {}
    plan, cached = service.plan("ảnh Gumac", diagnostics)
    assert plan.query_type == "single" and not cached
    assert diagnostics["route"] == "heuristic"


def test_timing_is_isolated_between_concurrent_requests():
    def request(i):
        with capture() as values:
            with span(str(i)):
                pass
        return values

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(request, range(8)))
    assert [set(v) for v in results] == [{str(i)} for i in range(8)]


def test_requested_count_is_preserved(planner):
    plan = planner.decide("Tìm 2 ảnh về Gumac").plan
    assert plan.steps[0].count == 2


def test_each_target_preserves_its_count(planner):
    plan = planner.decide("Tìm 2 ảnh về Gumac và 3 ảnh về Canifa").plan
    assert [s.count for s in plan.steps] == [2, 3]


def test_default_mode_preserves_llm_path(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_LOCAL_MODE", "off")
    service = SearchService(tmp_path)
    service.load = Mock(side_effect=AssertionError("No extra loading with heuristic disabled"))
    assert service.local_plan("ảnh Gumac").reason == "disabled"


def test_new_snapshot_replaces_names():
    old = HeuristicPlanner([{"entity_id": "a", "name": "Cửa hàng cũ"}])
    new = HeuristicPlanner([{"entity_id": "b", "name": "Cửa hàng mới"}])
    assert old.decide("ảnh Cửa hàng cũ").plan is not None
    assert new.decide("ảnh Cửa hàng cũ").plan is None
    assert new.decide("ảnh Cửa hàng mới").plan is not None


def test_playground_can_use_heuristic_without_paid_client(tmp_path, monkeypatch, planner):
    from image_search.playground import PlaygroundService

    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_LOCAL_MODE", "heuristic")
    search = SearchService(tmp_path)
    search.load = Mock()
    search.local_planner = planner
    monkeypatch.setattr("image_search.planner.router.make_client", Mock(side_effect=AssertionError))
    result = PlaygroundService(search).run("ảnh Gumac", "planner", "hybrid")
    assert result["planner"]["route"] == "heuristic"
    assert result["planner"]["status"] == "ok"
    assert result["planner"]["input_tokens"] == 0


@pytest.mark.parametrize(
    "text",
    [
        "Bạn tìm giúp một ảnh thuộc Gumac được không?",
        "Có hình nào chụp Gumac không, gửi mình xem với.",
        "Mình đang tìm tư liệu về Gumac, có ảnh nào trong kho không?",
        "Mình muốn xem Gumac trông như thế nào qua ảnh.",
        "Cần ảnh minh họa cho bài viết về Gumac.",
        "Cho mình xem hình của Gumac nhé.",
        "Cho toi xem hinh anh cua Gumac.",
    ],
)
def test_request_wrappers_do_not_become_negation(planner, text):
    plan = planner.decide(text).plan
    assert plan is not None
    assert plan.query_type == "single"
    assert plan.steps[0].entity_mention == "Gumac"


@pytest.mark.parametrize(
    "text",
    [
        "Ảnh Gumac không có người",
        "Ảnh Gumac chưa có người",
        "Hồ Gươm không người",
        "Gumac vắng người",
        "vợ của Nam",
        "quê Nam",
        "nơi quay phim Kong ở Ninh Bình",
        "công trình do kiến trúc sư thiết kế",
        "ảnh công viên ở Hà Nội có mặt tiền đỏ",
        "ảnh bên trong tòa nhà có mái đỏ ở Gumac",
        "ảnh Gumac hoặc Canifa",
        "ảnh Gumac với Canifa",
        "ảnh Gumac không, gửi mình xem với",
    ],
)
def test_short_queries_and_place_names_do_not_bypass_complexity(planner, text):
    assert planner.decide(text).plan is None


def test_visual_details_stay_in_search_text(planner):
    text = "khu trưng bày tại Gumac"
    step = planner.decide("Cần ảnh " + text).plan.steps[0]
    assert step.entity_mention == "Gumac"
    assert step.search_text == text
    step = planner.decide("ảnh Gumac trong giai đoạn còn thi công").plan.steps[0]
    assert "trong giai đoạn còn thi công" in step.search_text


def test_unicode_punctuation_and_conjunctions_inside_names():
    import unicodedata

    planner = HeuristicPlanner(
        [
            {"entity_id": "a", "name": "Hội An, Quảng Nam"},
            {"entity_id": "b", "name": "Mộ và khu lưu niệm Nguyễn Du"},
        ]
    )
    query = unicodedata.normalize("NFD", "ẢNH   Hội An ,Quảng Nam")
    plan = planner.decide(query).plan
    assert plan.query_type == "single"
    assert plan.steps[0].entity_mention == "Hội An, Quảng Nam"
    plan = planner.decide("ảnh Mộ và khu lưu niệm Nguyễn Du và ảnh Hội An, Quảng Nam").plan
    assert plan.query_type == "multi-target"
    assert len(plan.steps) == 2


def test_explicit_lists_keep_counts_and_scope(planner):
    plan = planner.decide("Tìm giúp 2 ảnh cho mỗi mục, gồm Gumac; Canifa; Chợ A").plan
    assert len(plan.steps) == 3
    assert [s.count for s in plan.steps] == [2, 2, 2]
    plan = planner.decide("Với Gumac, tìm một ảnh ban ngày và một ảnh ban đêm").plan
    assert [s.entity_mention for s in plan.steps] == ["Gumac", "Gumac"]
    assert [s.count for s in plan.steps] == [1, 1]


def test_fuzzy_link_rejects_ambiguity_numbers_and_new_qualifiers():
    planner = HeuristicPlanner(
        [
            {"entity_id": "a", "name": "Khu đô thị The Manor Central Park"},
            {"entity_id": "b", "name": "Canifa 15 Cộng Hòa"},
        ]
    )
    plan = planner.decide("ảnh Khu đô thị The Manor Centarl Park").plan
    assert plan.steps[0].entity_mention == "Khu đô thị The Manor Central Park"
    for text in [
        "ảnh Khu đô thị The Manor Central Park không",
        "ảnh Khu đô thị The Manor Central Park ở Hà Nội",
        "ảnh Canifa 16 Cộng Hòa",
    ]:
        assert planner.decide(text).plan is None
    ambiguous = HeuristicPlanner(
        [
            {"entity_id": "a", "name": "Khu đô thị The Manor Central Park"},
            {"entity_id": "b", "name": "Khu đô thị The Manor Central Parks"},
        ]
    )
    assert ambiguous.decide("ảnh Khu đô thị The Manor Centarl Park").plan is None


def test_unknown_short_name_is_not_automatically_single(planner):
    assert planner.decide("Nguyễn Văn A").plan is None
    assert planner.decide("ảnh Hà Nội").plan is None
    assert planner.decide("ảnh không gian bên trong công trình").plan.query_type == "single"


@pytest.mark.parametrize(
    ("text", "part", "expected"),
    [
        ("cho a", "cho a", (0, 5)),
        ("anh cho an dong q5", "cho an dong", (4, 15)),
        ("cho an dongx cho an dong", "cho an dong", (13, 24)),
        ("xcho an dong", "cho an dong", None),
        ("ga_nha trang", "nha trang", None),
    ],
)
def test_whole_word_matches_like_word_boundary_regex(text, part, expected):
    assert whole_word(text, part) == expected


def test_loaded_snapshot_skips_reload_until_active_config_changes(tmp_path):
    from types import SimpleNamespace
    from uuid import uuid4

    service = SearchService(tmp_path)
    config = {
        "id": uuid4(),
        "graph_config": {"open_hash": "g1"},
        "vector_index": {"collection": "c1", "index_sha256": "i1", "metadata_sha256": "m1"},
    }
    library = MagicMock()
    library.active_config.side_effect = lambda conn: config
    library.check_index = Mock()
    service.library = library
    service.engine = SimpleNamespace(vector_store=SimpleNamespace(collection="c1"))
    service.index = {"index_sha256": "i1", "search_metadata_sha256": "m1"}
    service.encoder = object()
    service.loaded_config_id = config["id"]
    service.loaded_graph_config = {"open_hash": "g1"}
    assert service.loaded_snapshot_current(True)
    library.check_index.assert_called_once_with(config["vector_index"], service.index)
    config = {**config, "id": uuid4()}
    assert not service.loaded_snapshot_current(True)
    service.encoder = None
    service.loaded_config_id = config["id"]
    assert not service.loaded_snapshot_current(True)
    assert service.loaded_snapshot_current(False)
