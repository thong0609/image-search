from image_search.planner.local_graph import LocalGraphRanker, split_request


def test_split_keeps_target_separate_from_place_evidence():
    result = split_request("Cho xem ảnh nhân viên cho hươu ăn ở công viên có cổng sắt trắng.")
    assert result.image_text == "nhân viên cho hươu ăn"
    assert result.scope_text == "công viên có cổng sắt trắng"
    assert result.split_confident
    result = split_request("ảnh mặt tiền màu đỏ")
    assert result.image_text == "mặt tiền màu đỏ"
    assert result.scope_text is None


def test_ranked_candidates_are_unverified_and_evidence_keeps_source_scope():
    artifact = {
        "entities": [
            {"id": "gate", "name": "Cổng sắt trắng", "record_ids": ["r1"]},
            {"id": "red", "name": "Đỏ", "record_ids": ["r2"]},
            {"id": "other", "name": "Mái", "record_ids": ["r2"]},
        ],
        "relations": [{"id": "color", "name": "HAS_COLOR", "definition": "màu sắc"}],
        "sources": [{"record_id": "r1", "entity_id": "A"}, {"record_id": "r2", "entity_id": "B"}],
        "facts": [
            {
                "id": "f",
                "source": "other",
                "relation": "color",
                "target": "red",
                "record_ids": ["r2"],
            }
        ],
    }
    ranker = LocalGraphRanker(artifact)
    results = ranker.rank("không khớp", [("gate", 0.9)])
    assert [r["entity_id"] for r in results] == ["A"]
    assert results[0]["verified"] is False
    assert results[0]["mode"] == "unverified"
    assert ranker.rank("không khớp", [("missing", 0.8)]) == []
