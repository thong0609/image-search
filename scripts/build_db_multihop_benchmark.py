# ruff: noqa: E501  (question table is data; one question per line for review)
"""Build a graph-grounded multi-hop benchmark from hand-written questions over mined chains.

Every question was written for one 2-hop chain of facts that share a source record in
the published graph. Answer images are the images of those records (non-exhaustive:
other images may also match visually). "explicit" questions state each relation with a
word from the reviewed relation groups; "implicit" ones leave it to compounds, synonyms
or paraphrases. Reads the chain file produced by mining; writes no database.
"""

import argparse
import json
from pathlib import Path

# (chain index, group, text, targets, places). Targets/places use DB names.
QUESTIONS = [
    # --- explicit: relation words as in the reviewed literal groups ---
    (16, "explicit", "Tìm ảnh khán đài có dãy ghế màu xanh dương.", ["khán đài"], []),
    (
        31,
        "explicit",
        "Tìm ảnh cổng Lũy Đồng Hới xây bằng gạch có màu đỏ.",
        ["cổng lũy đồng hới"],
        ["Quảng Bình"],
    ),
    (
        28,
        "explicit",
        "Tìm ảnh cổng Lũy Đồng Hới có tháp canh, xung quanh là hàng rào đá.",
        ["cổng lũy đồng hới"],
        ["Quảng Bình"],
    ),
    (36, "explicit", "Tìm ảnh hồ nước phản chiếu tượng thánh và cổng tam quan.", ["hồ nước"], []),
    (48, "explicit", "Tìm ảnh du thuyền trang trí đèn lồng đi trên sông Hương.", ["du thuyền"], []),
    (56, "explicit", "Tìm ảnh thuyền gỗ neo đậu gần bờ chờ đón du khách.", ["thuyền gỗ"], []),
    (
        87,
        "explicit",
        "Tìm ảnh trực thăng quân sự màu xanh rêu được trưng bày tại căn cứ Khe Sanh.",
        ["trực thăng quân sự"],
        ["Quảng Trị"],
    ),
    (90, "explicit", "Tìm ảnh nhóm học sinh mặc đồng phục màu hồng.", ["nhóm học sinh"], []),
    (
        98,
        "explicit",
        "Tìm ảnh chợ Đầm Nha Trang có sạp bán quần áo và phụ kiện.",
        ["chợ đầm nha trang"],
        ["Khánh Hòa"],
    ),
    (
        137,
        "explicit",
        "Tìm ảnh chợ đêm Nha Trang trang trí đèn lồng vào ban đêm.",
        ["chợ đêm nha trang"],
        ["Khánh Hòa"],
    ),
    (
        100,
        "explicit",
        "Tìm ảnh đường chạy điền kinh màu đỏ bao quanh khu vực thi đấu.",
        ["đường chạy điền kinh"],
        [],
    ),
    (108, "explicit", "Tìm ảnh thuyền bán trái cây trên sông.", ["thuyền bán trái cây"], []),
    (122, "explicit", "Tìm ảnh hành khách kéo vali chờ lên xe.", ["hành khách"], []),
    (113, "explicit", "Tìm ảnh sân Hàng Đẫy có khán đài và treo cờ Tổ quốc.", ["sân hàng đẫy"], []),
    (
        140,
        "explicit",
        "Tìm ảnh hồ bơi ngoài trời có hàng ghế nghỉ và cây cọ xanh.",
        ["hồ bơi ngoài trời"],
        [],
    ),
    (
        147,
        "explicit",
        "Tìm ảnh biển hiệu cửa hàng nền màu xanh có chữ màu vàng.",
        ["biển hiệu cửa hàng"],
        [],
    ),
    (15, "explicit", "Tìm ảnh cổng vòm làm bằng tre nứa được chiếu sáng.", ["cổng vòm"], []),
    (
        25,
        "explicit",
        "Tìm ảnh nhà thờ Kiên Lao theo phong cách kiến trúc Gothic có cửa sổ vòm lớn.",
        ["nhà thờ kiên lao"],
        [],
    ),
    (
        77,
        "explicit",
        "Tìm ảnh nhà thờ Sở Kiện phong cách Gothic nằm ở vùng quê.",
        ["nhà thờ sở kiện"],
        [],
    ),
    (
        44,
        "explicit",
        "Tìm ảnh đoàn tàu chạy trên đường ray trên cao giữa khu dân cư.",
        ["đoàn tàu"],
        [],
    ),
    (93, "explicit", "Tìm ảnh thuyền nhỏ đi trên mặt hồ màu xanh thẳm.", ["thuyền nhỏ"], []),
    (97, "explicit", "Tìm ảnh xe mô tô đua màu đỏ chạy trên đường đua.", ["xe mô tô đua"], []),
    (
        106,
        "explicit",
        "Tìm ảnh nhà phố phong cách hiện đại được cây xanh bao quanh.",
        ["nhà phố"],
        [],
    ),
    (
        54,
        "explicit",
        "Tìm ảnh dãy shophouse Hải Âu màu trắng ở phân khu Hải Âu.",
        ["dãy shophouse hải âu"],
        [],
    ),
    (
        95,
        "explicit",
        "Tìm ảnh nhiều người tham gia lễ hội diễn ra trước tòa nhà hai tầng.",
        ["nhiều người"],
        [],
    ),
    (
        135,
        "explicit",
        "Tìm ảnh quầy hàng trưng bày thiết bị điện tử và đồ gia dụng.",
        ["quầy hàng trưng bày"],
        [],
    ),
    (
        72,
        "explicit",
        "Tìm ảnh thuyền du lịch đi trên sông Hương vào ban đêm.",
        ["thuyền du lịch"],
        [],
    ),
    (119, "explicit", "Tìm ảnh du thuyền chở khách đi trên sông.", ["du thuyền"], []),
    (
        8,
        "explicit",
        "Tìm ảnh biệt thự và dãy nhà phố nằm dọc bờ biển.",
        ["biệt thự", "dãy nhà phố"],
        [],
    ),
    (91, "explicit", "Tìm ảnh logo Elise màu vàng gắn trên tường.", ["logo elise"], []),
    # --- implicit: compounds, synonyms, paraphrased relations ---
    (
        22,
        "implicit",
        "Cổng gạch của Lũy Đồng Hới lúc nắng chiều xuyên qua.",
        ["cổng lũy đồng hới"],
        ["Quảng Bình"],
    ),
    (
        3,
        "implicit",
        "Ảnh khách du lịch đang chụp chiếc thuyền rồng chạm trổ hoa văn.",
        ["du khách"],
        [],
    ),
    (4, "implicit", "Cô gái trong tà áo dài truyền thống chụp hình thuyền rồng.", ["du khách"], []),
    (
        14,
        "implicit",
        "Chiếc thuyền chở đầy hoa súng lướt trên làn nước xanh biếc.",
        ["thuyền hoa súng"],
        [],
    ),
    (21, "implicit", "Người lái đò chèo thuyền đưa khách du lịch đi.", ["người lái đò"], []),
    (34, "implicit", "Dòng nước xanh len giữa hai vách núi đá vôi.", ["mặt nước"], []),
    (45, "implicit", "Bà chèo ghe chất đầy trái cây.", ["người phụ nữ"], []),
    (53, "implicit", "Tìm ảnh cây cầu gỗ trắng.", ["cây cầu gỗ trắng"], []),
    (75, "implicit", "Thiếu nữ ngồi giữa thuyền hoa súng trôi trên suối.", ["thiếu nữ"], []),
    (82, "implicit", "Ngôi thánh đường bằng đá mái đỏ ở Sở Kiện.", ["nhà thờ sở kiện"], []),
    (86, "implicit", "Cổng chào rực rỡ ánh đèn thu hút đông người tham quan.", ["cổng chào"], []),
    (92, "implicit", "Những chiếc xuồng nhỏ đưa khách lướt trên mặt nước.", ["thuyền nhỏ"], []),
    (103, "implicit", "Thác Suối Mỡ đổ dòng nước trắng xóa.", ["thác nước suối mỡ"], []),
    (120, "implicit", "Lối đi lát gạch dẫn xuyên qua vòm cửa cổ kính.", ["con đường lát gạch"], []),
    (126, "implicit", "Ghe chất đầy nông sản và trái cây.", ["ghe thuyền"], []),
    (131, "implicit", "Khách đến ngắm thác Suối Mỡ chảy qua các tảng đá.", ["du khách"], []),
    (141, "implicit", "Người dạo bộ ven hồ dưới tán thông.", ["du khách"], []),
    (148, "implicit", "Bảng hiệu Biluxury Family chữ vàng.", ["biển hiệu cửa hàng"], []),
    (
        59,
        "implicit",
        "Cảnh hoàng hôn buông xuống hồ Xuân Hương ở Đà Lạt.",
        ["hồ xuân hương"],
        ["Lâm Đồng"],
    ),
    (
        69,
        "implicit",
        "Tổ trọng tài bước ra sân Hàng Đẫy trước giờ bóng lăn.",
        ["các trọng tài"],
        [],
    ),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chains", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    chains = {c["i"]: c for c in json.loads(args.chains.read_text())}
    queries, answers, gold, review = [], [], {}, []
    for n, (index, kind, text, targets, places) in enumerate(QUESTIONS, 1):
        chain = chains[index]
        qid, intent = f"db-q{n:03d}", f"db-chain-{index}"
        queries.append(
            dict(
                query_id=qid,
                text=text,
                type="multi-hop",
                split="db-dev",
                answerable=True,
                synthetic=True,
                reviewed=False,
                intent_id=intent,
                report_group=kind,
            )
        )
        answers.append(
            dict(
                query_id=qid,
                targets=[dict(image_ids=chain["images"], required=1)],
                source_record_ids=chain["records"],
                exhaustive=False,
                label_basis="graph_chain_shared_record",
            )
        )
        triples = [
            [chain["a"].lower(), chain["g1"], chain["b"].lower()],
            [chain["b"].lower(), chain["g2"], chain["c"].lower()],
        ]
        gold[intent] = dict(target=targets, places=places, triples=triples)
        review.append(
            f"| {qid} | {kind} | {text} | {chain['a']} —{chain['r1']}— {chain['b']} "
            f"—{chain['r2']}— {chain['c']} | {chain['places'][0]} | {len(chain['images'])} |"
        )
    write = lambda name, rows: (args.output_dir / name).write_text(  # noqa: E731
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    )
    write("queries.jsonl", queries)
    write("answers.jsonl", answers)
    (args.output_dir / "gold.json").write_text(json.dumps(gold, ensure_ascii=False, indent=1))
    (args.output_dir / "review.md").write_text(
        "# Bộ câu hỏi multi-hop dựng từ graph (50 câu)\n\n"
        "Mỗi câu viết cho một chuỗi 2 fact cùng bản ghi. Đáp án: ảnh của bản ghi đó "
        "(không đầy đủ). explicit = quan hệ nói rõ như DB; implicit = ngầm/đồng nghĩa.\n\n"
        "| ID | Loại | Câu hỏi | Chuỗi trong DB | Bản ghi | Số ảnh đáp án |\n"
        "|---|---|---|---|---|---|\n" + "\n".join(review) + "\n"
    )
    print(
        len(queries), "queries", sum(q["report_group"] == "explicit" for q in queries), "explicit"
    )


if __name__ == "__main__":
    main()
