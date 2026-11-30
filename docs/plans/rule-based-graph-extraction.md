# Kế hoạch thử nghiệm: trích xuất graph theo luật, không dùng LLM

Nhánh: `experiment/rule-based-graph-extraction` (tách từ `feature/paper-fallback-planner`).

## Mục tiêu

Kiểm tra xem graph dựng bằng luật tiếng Việt (Stanza + bảng quan hệ đã review) có cho
chất lượng tìm ảnh tương đương hoặc tốt hơn graph hiện tại (do LLM/Codex trích) hay không.
Thử nghiệm không thay đổi luồng offline đang dùng và không ghi đè generation đang phục vụ.

## Phạm vi

- Đầu vào: các bản ghi `approve=yes` đang có trong catalog (1.973 bản ghi, 182 nơi):
  `entity_name`, `mo_ta` (caption). Metadata được coi là đáng tin, không kiểm chứng ngoài.
- Không gọi LLM, không gọi API trả phí.
- Đầu ra: một generation thử nghiệm riêng trong Neo4j (`rule-v1-…`), chỉ dùng cho đánh giá.
  Generation đang phục vụ, Qdrant và luồng nạp dữ liệu trên website giữ nguyên.

## Phương pháp

1. Phân tích caption bằng Stanza (cùng pipeline với planner).
2. Cụm danh từ: danh từ đầu cụm cùng `compound`/`flat`/`nmod` không có giới từ.
   Tính từ màu, chất liệu, hình dạng, kích thước, phong cách, trạng thái tách thành node
   thuộc tính (theo bảng từ vựng đã review trong `planner/paper/types.py`).
3. Quan hệ (tập đóng, đúng tên nhóm trong `planner/paper/relations.py`):
   - thuộc tính bổ nghĩa danh từ → `HAS_COLOR`, `MADE_OF`, `HAS_SHAPE`, `HAS_SIZE`,
     `HAS_STYLE`, `HAS_STATE`;
   - giới từ/từ chỉ quan hệ nối hai cụm (ở, trong, trên, cạnh, trước, của, với…) →
     nhóm có literal tương ứng;
   - động từ nối chủ ngữ và tân ngữ → nhóm có literal tương ứng ("bán", "chở", "mặc"…);
   - "X với Y" / "X có Y" → `HAS_PART`.
4. Type: luật đầu cụm và từ vựng thuộc tính đã review; danh từ không có luật → `Object`.
5. Node theo từng nơi (scope) như graph hiện tại; mỗi fact giữ `record_ids` để truy nguồn.

## Đánh giá

So sánh generation hiện tại với generation theo luật, cùng code planner và cùng cấu hình:

- Chất lượng tìm ảnh: `scripts/evaluate_paper_planner.py` trên bộ dev 230 câu (chính) và
  bộ 50 câu dựng từ graph (phụ; thiên vị graph hiện tại vì được dựng từ nó).
- Chất lượng diễn giải: P/R/F1 kiểu bài báo trên 31 câu multi-hop dev.
- Chất lượng dữ liệu: số node, fact, số loại quan hệ, tỷ lệ Unknown, fact trên bản ghi,
  và tỷ lệ triple chuẩn (gold) có mặt trong graph ở bản ghi của ảnh đúng.
- Độ trễ end-to-end của luồng tích hợp.

## Tiêu chí quyết định

- Tốt hơn hoặc tương đương (chênh nDCG@10 trên dev trong khoảng ±0,01 ở mọi nhóm, không
  nhóm nào giảm quá 0,02): giữ hướng không LLM hoặc áp dụng phương án lai
  (luật trước, LLM có schema đóng cho phần còn lại). Đổi luồng offline là bước riêng,
  phải hỏi lại trước khi làm.
- Kém hơn: giữ luồng hiện tại, chỉ bổ sung bước kiểm tra chất lượng khi publish.

## Rủi ro đã biết

- Độ phủ thấp hơn LLM: chỉ lấy được quan hệ câu chữ nói rõ.
- Stanza có thể phân tích sai cụm danh từ dài hoặc câu nhiều mệnh đề.
- Bộ 50 câu thiên vị graph cũ; kết luận chính dựa trên bộ dev.

## Kết quả (2026-11-30)

Generation thử nghiệm: `rule-v1-26836e7f06dc0d51` (54 s, 0 lời gọi LLM). So với generation
đang phục vụ, cùng code planner (đã sửa lỗi tách dấu câu cho cả hai lượt chạy).

| Chỉ số dữ liệu | Hiện tại (LLM) | Theo luật |
|---|---|---|
| Node / fact | 3.421 / 3.873 | 5.719 / 5.059 |
| Loại quan hệ | 756 | 28 |
| Node Unknown / mặc định Object | 19,8% / 16,3% | 0% / 51,4% |
| Bản ghi có fact | 98,8% | 97,2% |
| Triple chuẩn có trong graph (dev multi-hop) | 13,7% | 7,2% |

Bộ dev 230 câu, nDCG@10 luồng tích hợp (`rule-compare-dev-*`):

| Nhóm | Hiện tại | Theo luật |
|---|---|---|
| single canonical | .791 | .799 |
| single robustness | .930 | .926 |
| multi-target canonical / robustness | .569 / .602 | .569 / .602 |
| multi-hop canonical / robustness | .409 / .333 | .409 / .333 |

Diễn giải (31 câu multi-hop): F1 .32 / .32, độ chính xác triple .58 / .72.
Độ trễ p90 tích hợp: 243 / 272 ms.

Bộ 50 câu dựng từ graph hiện tại (thiên vị graph cũ, `rule-compare-db-*`): câu rõ
.792 → .708, câu ngầm .629 → .566 (thấp hơn baseline .626).

Kết luận theo tiêu chí: trên bộ dev, hai graph **tương đương** (mọi nhóm trong ±0,01).
Graph theo luật ổn định, từ vựng đóng và rẻ, nhưng chứa ít quan hệ có trong câu hỏi hơn
(7,2% so với 13,7%) và kém rõ trên bộ câu dựng từ graph cũ. Việc chọn giữ không LLM hay
áp dụng phương án lai cần người dùng quyết định trước khi đổi luồng offline.

### Mở rộng bảng type (rule-v2, `rule-v1-b73d9266a5111ae8`)

Thêm từ bao bọc ("hệ thống", "dòng", "hai"…) và đầu cụm phổ biến (nơi chốn, đồ vật,
khái niệm). Node mặc định `Object` 51,4% → 34,6%. Kết quả tìm ảnh không đổi so với
rule-v1 ở mọi nhóm (dev và bộ 50 câu); độ chính xác triple .72 → .76; triple chuẩn có
trong graph vẫn 7,2%; p90 239 ms. Type không phải điểm nghẽn: điểm nghẽn là số quan hệ
trích được, đúng phần phương án lai nhắm tới.

### Phương án lai (`hybrid-v1-435edfd4369b0007`)

Luật v2 làm nền; `gpt-6-luna` bổ sung fact thiếu theo schema đóng (30 nhóm, type cố định),
fact không có căn cứ trong văn bản bị loại. 369 request (3 lỗi còn lại, ~1,2% bản ghi),
~1,14 triệu token, ~7 phút; +3.263 fact, 38 fact bị loại.

| Chỉ số | Hiện tại (LLM) | Luật v2 | Lai |
|---|---|---|---|
| Fact / bản ghi | 1,96 | 2,56 | 3,97 |
| Loại quan hệ | 756 | 28 | 31 (đóng) |
| Triple chuẩn có trong graph | 13,7% | 7,2% | 11,5% |
| Dev, nDCG@10 tích hợp: single canonical / robustness | .791 / .930 | .799 / .926 | .797 / .926 |
| Dev: multi-target, multi-hop | như nhau | như nhau | như nhau |
| Bộ 50 câu: rõ / ngầm (baseline .607 / .626) | .792 / .629 | .708 / .566 | .758 / .583 |
| Diễn giải dev, F1 | .32 | .32 | .28 |
| Độ trễ p90 | 243 ms | 239 ms | 247 ms |

Trên bộ dev, cả ba graph tương đương: chất lượng câu hỏi thật đến từ heuristic và liên kết
địa danh, không phụ thuộc nguồn graph. Phương án lai thu hẹp phần lớn khoảng cách trên bộ
50 câu (thiên vị graph cũ) nhưng tốn phí; với câu ngầm, cả luật và lai đều thấp hơn
baseline (tăng điểm sai phạm vi), cần xem xét trước khi dùng.

## Quyết định (2026-11-30)

Người dùng chọn **phương án lai**. Bước tiếp theo (chưa làm): đưa trích theo luật + LLM
schema đóng vào luồng offline/nạp dữ liệu, kèm xử lý tăng điểm sai phạm vi ở câu ngầm.

## Tích hợp (nhánh `feature/hybrid-offline-extraction`)

`run_parallel(mode=...)` hỗ trợ `llm` (cũ, giữ nguyên checkpoint), `rules` và `hybrid`; cả hai
chế độ mới xuất đúng hợp đồng triple kèm type, nên build/chuẩn hóa/staging/publish không đổi.
Admin chọn chế độ khi tạo job (`graph_mode`, mặc định `hybrid`); CLI `extract-many --mode`.
Chế độ `rules` không gọi LLM ở cả chuẩn hóa. Quan hệ thuộc tập đóng chỉ khớp chính xác, không
bị gộp vào tên quan hệ tự do cũ. Lệnh CLI `resolve` (chuẩn hóa thủ công) vẫn dùng LLM.
