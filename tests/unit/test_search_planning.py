"""Lập kế hoạch của màn hình tìm ảnh: chỉ bộ luật, không gọi LLM."""

from unittest.mock import Mock

import pytest

from image_search.planner.heuristic import Decision
from image_search.search import SearchService


@pytest.mark.parametrize("mode", ["off", "heuristic"])
def test_search_plan_never_creates_an_llm_client(tmp_path, monkeypatch, mode):
    pytest.importorskip("openai")
    from image_search.planner import router

    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_LOCAL_MODE", mode)
    monkeypatch.setenv("IMAGE_SEARCH_PAPER_FALLBACK", "false")
    monkeypatch.setattr(router, "make_client", Mock(side_effect=AssertionError("Không gọi LLM")))
    service = SearchService(tmp_path)
    service.load = Mock()
    service.local_planner.decide = Mock(return_value=Decision(None, "no_rule"))
    assert service.plan("ảnh chợ có cổng màu đỏ") == (None, False)


def test_current_settings_reuses_instance_until_environment_changes(monkeypatch, tmp_path):
    from image_search.config import current_settings
    from image_search.planner.settings import PlannerSettings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_MODEL", "a")
    first = current_settings(PlannerSettings)
    assert current_settings(PlannerSettings) is first
    monkeypatch.setenv("IMAGE_SEARCH_PLANNER_MODEL", "b")
    assert current_settings(PlannerSettings).model == "b"
    (tmp_path / ".env").write_text("IMAGE_SEARCH_PLANNER_MAX_QUERY_CHARS=77\n")
    monkeypatch.delenv("IMAGE_SEARCH_PLANNER_MODEL")
    assert current_settings(PlannerSettings).max_query_chars == 77
