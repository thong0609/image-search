# Luồng tìm kiếm hiện tại

```mermaid
flowchart LR
    Q[Câu hỏi] --> P[Planner: OpenAI]
    P --> C[Code suy ra bước và dependency]
    C --> S{Phạm vi nơi chứa}
    S -->|tên hoặc quan hệ| G[Neo4j]
    S -->|mô tả ở cảnh khác| B[Visual bridge]
    G --> R[Vector + BM25 + RRF trong phạm vi]
    B --> R
    Q --> W[Tìm cả câu]
    R --> L[Danh sách ảnh mỗi mục tiêu]
    W --> L
```

| Thành phần | Code |
|---|---|
| Prompt, gọi API | `planner/router.py` |
| Phân tích → kế hoạch | `planner/draft.py`, `planner/schemas.py` |
| Thực thi kế hoạch, visual bridge | `retrieval/executor.py` |
| Ghép danh sách | `retrieval/listing.py` |
| Vector, BM25, RRF | `retrieval/engine.py`, `retrieval/keyword.py` |

Hybrid có công tắc `IMAGE_SEARCH_RETRIEVAL_TEXT_VECTORS`: khi bật, thêm một bảng xếp hạng từ
vector SigLIP2 của `entity_name. mo_ta` vào RRF với trọng số bằng nhau (1:1:1, `k=60`). Mỗi record
có vector riêng trong Qdrant; điểm ảnh là điểm cao nhất của các record hợp lệ. Khi lọc theo nơi,
chỉ record thuộc nơi đó được tính. Label và tiêu đề trang vẫn nằm trong BM25. Không encode thêm
câu hỏi, không thêm model. Mặc định tắt: hybrid giữ hai nhánh ảnh và BM25 (1:1).
Kết quả A/B và giới hạn ở [đánh giá](../evaluation/results.md).

## Planner

Prompt `planner-draft-scope-v6`, GPT-5 mini. Model **không** trả loại câu, bước hoặc dependency; chỉ
điền `QueryDraft`: nội dung ảnh đích, nơi chứa, và mỗi điều kiện thuộc ảnh (`image`) hay thuộc nơi chứa.
`compile_plan` suy ra kế hoạch:

- Nơi chứa chưa có tên, có mô tả riêng: `resolve_entity` rồi `retrieve_images` (multi-hop).
- Nơi chứa có tên: trả ảnh trực tiếp; mô tả giữ ở `identity_text`, chỉ dùng khi graph không có tên đó.
- Một quan hệ trực tiếp với anchor có tên là bộ lọc của bước trả ảnh; từ hai quan hệ trở lên cần
  `resolve_entity`.
- Ảnh đích chính là nơi đó thì mọi mô tả là điều kiện ảnh. "Bên trong X" là cảnh khác của X.
- Cụm đứng trước nơi chứa trong câu không thể bổ nghĩa cho nơi đó.
- Tên riêng giữ nguyên cả cụm. "Nơi chứa" chỉ là chi tiết của mô tả thì bị bỏ; câu hỏi về kho ảnh
  ("có ảnh nào không") không phải mô tả.

`query_type`: single, multi-target, multi-hop hoặc unclear. Giới hạn 5 mục tiêu, 12 bước. Thiếu ngữ
cảnh thiết yếu ("ảnh vừa rồi") thì hỏi lại. Plan sai được ghi lỗi kèm `raw_output`, không đổi thành
route khác.

### Cache kế hoạch

Màn hình tìm ảnh giữ kế hoạch trong RAM (`planner/cache.py`, `IMAGE_SEARCH_PLANNER_CACHE_SIZE`, mặc định
1.000, 0 là tắt; bỏ câu lâu không dùng trước). Khóa gồm câu hỏi, prompt, model và mức suy luận.

- Gộp khác biệt về khoảng trắng, dấu câu cuối và dạng Unicode. Giữ dấu và chữ hoa/thường vì prompt dựa
  vào chữ hoa để nhận tên riêng.
- Chỉ lưu kế hoạch, không lưu ảnh; lỗi không được lưu. Câu trùng đang chạy dùng chung một lượt gọi.
- Mất khi khởi động lại. Playground và lệnh đo không dùng cache. `/v1/search` trả `plan_cached`.

Đo một câu single: lần đầu 15,8 giây; lặp lại 30 lượt p50/p90 200/239 ms, cùng kết quả.

## Xác định nơi chứa

- **Tên/quan hệ:** tra Neo4j theo tên chuẩn hóa và alias tường minh. `LOCATED_IN` bắc cầu: nằm trong
  quận thì nằm trong tỉnh; bộ phận nằm nơi công trình nằm. Không thực thi Cypher do model sinh.
- **Visual bridge** (mô tả nhìn thấy ở cảnh khác):
  1. Graph giới hạn phạm vi, không lọc kind/category. Entity chưa có vị trí nào được giữ vì chưa biết.
  2. Tìm ảnh khớp mô tả trong phạm vi bằng vector/BM25/RRF.
  3. Xếp hạng entity theo ảnh điểm cao nhất. Nơi graph xác nhận thắng nếu kém điểm đầu không quá
     `BRIDGE_MARGIN` (0,1), rồi so các ảnh sau; bằng hoàn toàn là mơ hồ.
  4. Tìm ảnh đích trong entity đứng đầu, không tự mở rộng sang cha/con.
- Tên không có trong graph: giữ trong câu tìm, không lọc được, ghi `unmatched_names`; chỉ khi câu có mô
  tả nhận diện. Tên có trong graph thì không nới.
- Kết quả bridge có `verification_status=visual_bridge_unverified`; `trace` giữ ứng viên, ảnh bằng chứng
  và `graph_confirmed`.
- Chưa hỗ trợ: "cùng thành phố/tỉnh…", "cách …", "chủ đầu tư", bán kính. "Gần …" được coi là mô tả
  nhìn thấy.

## Danh sách kết quả

Kiểu Google Images: luôn trả danh sách, không từ chối. Mỗi mục tiêu một nhóm tối đa `LIST_SIZE` (20) ảnh;
số ảnh nêu trong câu không cắt danh sách.

| Trường hợp | Danh sách |
|---|---|
| Tên/quan hệ khớp graph | Ảnh của phạm vi trước, tìm cả câu lấp phần sau |
| Nơi suy đoán qua bridge | Xen kẽ ảnh của nơi đó với tìm cả câu, giữ hạng 1 |
| Nhiều nơi bằng điểm | Ảnh của tất cả, xen kẽ như trên |
| Không khớp, quan hệ chưa hỗ trợ, planner lỗi | Tìm cả câu, `status=fallback_results`, lý do ở `resolution_status` |
| Cần làm rõ | Hỏi lại, không tìm |

Multi-target dùng phần câu riêng của từng mục tiêu. Mỗi ảnh có `source` là `place` hoặc `query`. Ghép
bằng RRF và thêm nơi thứ 2–3 đã thử, không tốt hơn ([kết quả](../evaluation/results.md)).

## Giới hạn

- Điều kiện thị giác chỉ được xếp hạng, chưa kiểm chứng; chưa có reranker.
- Planner chiếm phần lớn độ trễ, chưa đạt mục tiêu p90 < 300 ms.
- Tên có thật nhưng không có trong kho, kèm mô tả, có thể nhận ảnh của nơi khác.

## Graph triples đã nối với retrieval

Lượt nhập bật Luna công bố một phiên bản gồm vector ảnh, metadata, ánh xạ nguồn/ảnh và
graph quan hệ mở. Publisher kiểm tra graph Neo4j đọc lại đúng artifact/hash, rồi mới chuyển
`search_configs` trong một transaction PostgreSQL. Lỗi trước đó giữ phiên bản cũ phục vụ.
Snapshot mới hợp nhất facts đã công bố với extraction mới, bỏ provenance record đã thay thế/xóa.
Graph rỗng hợp lệ vẫn cho phép công bố ảnh. Không phải chờ xử lý hết toàn bộ dataset; một job
hoàn tất có thể công bố độc lập. Registry artifact/metadata nằm trong Qdrant.

Retrieval vẫn dùng ánh xạ source entity/image để lọc Qdrant trước cosine/BM25. Graph mở dùng
OfflineEntity/OfflinePredicate/OFFLINE_FACT theo generation, không tạo node nguồn CSV.
`source_scopes` trên entity là provenance; không coi nó là quan hệ ngữ nghĩa hoặc tự tạo PART_OF.
`GraphPattern` có tối đa 8 node/8 cạnh, liên thông, result_node, tên/giá trị và hướng quan hệ.
Tên biến do code tạo; predicate ID là tham số từ registry. Không chạy Cypher do LLM trả.
Tên riêng/giá trị khớp chính xác sau chuẩn hóa; loại bộ phận chung có thể dùng prefix có ranh giới
để 'mặt tiền' khớp 'Mặt tiền ga A', không khớp 'Mái ga A'.

Câu mẫu 'ảnh bên trong nơi có mặt tiền đỏ': graph tìm mặt tiền HAS_COLOR đỏ và PART_OF nơi;
trả source IDs của nơi, rồi hybrid một lần trong phạm vi đó. Kế hoạch có một retrieve_images,
không resolve_entity/visual bridge. Graph không khớp trả rỗng, không lấp ảnh toàn kho.
Cảnh bên trong được hybrid xếp hạng theo mô tả ảnh đích; chưa có bằng chứng xác nhận cảnh thì
không coi điểm hybrid là xác minh thị giác.

Planner giữ heuristic cho mẫu đơn giản. Với graph mở, phân tích LLM nhận registry liên quan
(tối đa 40 tên và 40 quan hệ được chọn theo các node liên quan), trả pattern có cấu trúc.
Code quyết định single/multi-target/multi-hop dựa trên mục tiêu và số cạnh. Cache gắn graph hash.
SearchService tự nạp lại khi collection hoặc graph_config thay đổi; Playground dùng cùng planner
quan hệ mở khi phiên bản đó đã active. Planner online vẫn dùng model cấu hình riêng của planner;
đổi model offline sang Luna không tự đổi model planner.

Giới hạn hiện tại: pattern thể hiện phép AND của quan hệ dương, đường đi hữu hạn; chưa có
phủ định quan hệ, phép tổng hợp/count hoặc OR nhiều nhánh. Tên bộ phận khác cách diễn đạt và
registry context bị thiếu có thể làm giảm recall. Chưa có số đo chất lượng/độ trễ thực tế sau
thay đổi này. Không tuyên bố đã đạt p90 500 ms.
