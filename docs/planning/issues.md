# Các issue cần xử lý

## ING-001 — Tiếp tục job đang tự retry và làm mất thông tin lỗi

- Trạng thái: đã tách resume_only/retry; retry giữ attempts và lỗi trước. Tracking mới giữ lỗi bước, request/token tích lũy qua resume; dữ liệu lịch sử không được ghi bởi bản cũ chưa thể khôi phục đầy đủ.
- Ghi nhận: 28/11/2026.
- Phạm vi: nhập CSV trên admin, điều khiển job và tracking.

### Hiện tượng

Trong khi nhập CSV, có các record tải ảnh lỗi. Admin nhấn Tạm dừng rồi Tiếp tục:
số lỗi trên UI giảm hoặc về 0, sau đó tăng lại khi các record tiếp tục thất bại.
Việc giảm bộ đếm không có nghĩa lỗi đã được xử lý thành công.

### Nguyên nhân đã xác nhận

`Imports.control()` trong `src/image_search/ingestion/service.py`, nhánh action=resume,
đang đổi các child job có status=failed và result.retryable=true thành pending,
đặt attempts=0 và xóa last_error. UI thống kê số lỗi theo trạng thái hiện tại,
nên không còn tính các record vừa bị chuyển về pending.
Nút trên frontend đang gộp “Tiếp tục / thử lại lỗi” trong
`frontend/src/features/auth/imports-screen.tsx`.

### Hành vi cần sửa

- Tách Tiếp tục và Thử lại phần lỗi thành hai thao tác rõ ràng, cả backend lẫn frontend.
- Tiếp tục chỉ xử lý công việc chưa xong; giữ nguyên các record đã failed.
- Thử lại phần lỗi mới xếp lại các record được chọn/hợp lệ vào hàng đợi retry.
- Không xóa lịch sử lỗi hoặc đặt lại tổng số lần thử khi resume/retry.
- Phân biệt record còn lỗi, record đang retry, record đã khôi phục thành công và số lần lỗi
  tích lũy. Không gọi record là đã khôi phục ngay khi đưa vào hàng đợi.
- Giữ checkpoint thành công, không tải/embedding/gọi model lại cho phần đã hoàn tất.

### Tiêu chí nghiệm thu

1. Job có N record lỗi: pause → resume vẫn giữ N record lỗi, không tự retry chúng.
2. Retry K record lỗi: hiển thị K record chờ/đang retry, vẫn xem được lỗi trước và tổng attempts.
3. Retry thất bại ghi thêm lần lỗi; retry thành công chuyển sang trạng thái phù hợp và
   ghi nhận đã khôi phục, không làm mất lịch sử.
4. Restart worker hoặc tải lại trang vẫn giữ lịch sử và bộ đếm nhất quán.
5. Có test tích hợp PostgreSQL cho pause/resume/retry và kiểm tra UI tương ứng.

### Liên quan cần kiểm tra

`Tracker` trong `src/image_search/graph/offline/parallel.py` cũng khởi tạo số request,
api_errors và token về 0 ở mỗi lượt chạy. Đây là bộ đếm mỗi lượt, cần phân biệt với
bộ đếm tích lũy của cả job; không cộng trùng checkpoint khi resume.
Lịch sử request/usage thành công và lỗi đã có trong các artifact attempts; cần đối chiếu
khi triển khai bộ đếm tích lũy. Circuit breaker có thể bắt đầu chuỗi lỗi liên tiếp mới khi
admin chủ động resume, nhưng không được xóa tổng số lỗi/chi phí của job.

## ING-002 — Original JPEG bị thumbnail ghi đè

- Sửa đường dẫn thumbnail sang thư mục riêng; test xác nhận bytes/hash/kích thước original giữ nguyên.
- Đã được người dùng cho phép tải lại original đúng hash và embedding lại ảnh bị ảnh hưởng.
- 28 ảnh không khôi phục được đúng hash được người dùng đồng ý loại khỏi lượt publish, giữ báo cáo lỗi.
- Không dùng nội dung mới của URL để thay thế ID ảnh cũ; không gọi LLM để sửa ảnh.

## ING-003 — Snapshot theo batch làm tăng collection và bộ nhớ

- Đã sửa batch dùng chung catalog Qdrant và staging Neo4j theo job.
- Đã được người dùng cho phép dọn snapshot không được tham chiếu sau khi kiểm tra checkpoint và catalog.
- Publish vẫn tạo snapshot đầy đủ; tối ưu bộ nhớ khi publish và vòng đời snapshot về sau còn cần hoàn thiện.

## ING-004 — Công bố cần thao tác admin

- Đã đổi worker sang dừng ở ready_to_publish sau khi xử lý.
- Chỉ action=publish của admin mới xếp công việc công bố; không tự công bố sau resume.
- Công bố phần hợp lệ có record lỗi trả completed_with_errors; giữ nguyên các record lỗi.
- Test PostgreSQL kiểm tra quyền admin, chặn publish sớm/lặp, và publish không chạy lại chuẩn hóa.

## ING-005 — Chuẩn hóa chặn điều phối trích xuất

- Đã tách hàng đợi embedding, chuẩn hóa và staging; mỗi bước bắt đầu ngay khi có batch.
- Các hàng đợi có giới hạn 32 batch, giữ một đầu ghi registry; không tạo collection theo batch.
- Checkpoint chuẩn hóa tồn tại trước staging để lỗi ghi graph không gây gọi LLM lại.
- Test có batch cố tình chậm/lỗi, kiểm tra bước trước tiếp tục, pause thoát hàng đợi đầy,
  resume giữ bộ đếm và không gọi lại API với extraction checkpoint.
- Chưa đo tải lớn bằng API thật sau thay đổi điều phối; lỗi gộp ngữ nghĩa của lượt thử
  19/11 là vấn đề riêng, chưa sửa trong thay đổi này.

## ING-006 — Chuẩn hóa Suzuka gộp hai đầu PART_OF thành cùng entity

- Ghi nhận: 29/11/2026. Trạng thái: hoãn sửa theo yêu cầu người dùng; giữ batch lỗi để xử lý sau.
- Import: `5b4fd2ae-2b26-4a18-9648-654e36eeea12`, CSV chiều 18/11/2026.
- Batch input hash: `178818f6b93ed710e8b7be238393008c5d83793dc9a579f2b857de1eda5d6c9c` (3 record Suzuka).
- Lỗi: `ValueError: Canonical merge tạo self-loop`, tại `graph/offline/catalog.py`, hàm `remap`.
- Triple nguồn: `Đường đua Trường đua Suzuka —PART_OF→ Trường đua Suzuka (Nhật)`.
  Mapping đã gán hai đầu về cùng ID `2b1211debf29f1a04a0b53e2e3ee9bf4a9d7506adaaddf4394325fad55fc25e3`.
- Chưa xác định quyết định sai bắt nguồn từ exact match, mapping cũ hay LLM. Luồng này không dùng RapidFuzz.
- Cần truy nguyên quyết định, chặn self-loop ở mọi nhánh trước commit, sửa mapping/alias liên quan,
  rồi chạy lại chuẩn hóa/staging của batch; giữ nguyên triple và embedding ảnh đã có.
- Không bỏ kiểm tra self-loop hoặc xóa triple để ép job thành công.

### Phần còn lại đã hoàn tất

Đối chiếu read-only Qdrant staging với checkpoint canonical và marker Neo4j staging:
1.973 record đủ điều kiện sau khôi phục ảnh; 1.970 record đã chuẩn hóa và staging xong.
Chỉ còn đúng 3 record Suzuka trên; không còn batch khác để chạy tiếp.
Lỗi xảy ra lúc 11:14:40, các batch khác tiếp tục đến 11:33:37 rồi job báo failed.
Không tự retry batch lỗi, không gọi thêm API, không tự publish hoặc loại record khỏi publish.
Job vẫn chưa ready_to_publish vì bước kiểm tra đủ record cuối lượt còn thiếu batch này.

### ING-007 — Tracking normalization còn đếm record đã bị loại

Trong lượt trên, UI báo normalization completed=1.995, failed=3 nhưng chỉ có 1.973 record hợp lệ.
Checkpoint extraction/batch giữ metadata trước khi loại ảnh; callback ghi số record theo batch gốc,
trong khi normalize_batch lọc lại theo record còn đủ điều kiện. Số chuẩn hóa hợp lệ đối chiếu được
là 1.970; phải sửa tracking để đếm ID còn đủ điều kiện, tách số liệu lịch sử khỏi tiến độ hiện tại.
Chưa sửa trong lượt kiểm tra này.

### ING-006 — Nguyên nhân và bản sửa 29/11/2026

- Đã truy ra quyết định LLM trong attempt `e77424c4540f3510d57ca07d920eeab57c17e004c514de2d68125eb693a85299-1795925651676131685.json`:
  gộp entity đường đua `38565369...` vào entity nơi sở hữu `2b1211de...`.
  Một batch đã hoàn tất dùng mapping này; batch có PART_OF sau đó dùng lại mapping mà
  nhánh cached/exact trước đây không kiểm tra exclusions trước commit.
- Bổ sung `safe_target` cho cả cached mapping, exact match, quyết định LLM và tạo mới.
  Khi match làm hai đầu quan hệ thành một, giữ entity riêng trước khi ghi alias/mapping.
- Sửa có backup tại `var/repairs/suzuka-20261129/`: gỡ alias sai, tách entity đường đua,
  dựng lại các fact bị ảnh hưởng từ triple/mapping cũ; không yêu cầu trích xuất lại.
- Tracking normalization/staging đổi sang khóa record ID để tránh đếm trùng các checkpoint
  batch cũ; record đã bị loại không được tính vào tiến độ hiện tại. Lịch sử lỗi vẫn được giữ.

### Kết quả xác minh ING-006 / ING-007

- Sửa xong Suzuka, gỡ alias sai khỏi catalog và checkpoint liên quan; không gọi API LLM
  (0 request), không trích xuất lại hoặc embedding lại ảnh.
- 1.973/1.973 record hợp lệ đã chuẩn hóa/staging. Artifact tổng hợp có 3.873 fact;
  không có self-loop, các fact đều tồn tại trong Neo4j staging.
- Backend tracking: extraction=normalization=staging=1.973, failed hiện tại=0;
  lịch sử 1 lỗi normalization vẫn được giữ. `can_publish=true`, `published=0`.
- Đã bổ sung ưu tiên checkpoint hiện hành và bỏ provenance trùng ở bước tổng hợp;
  checkpoint trước loại ảnh không được gộp lại cùng record.
- Bằng chứng: `var/repairs/suzuka-20261129/verified.json`, backup và script sửa trong cùng thư mục.
- Kiểm tra toàn bộ trước chỉnh tổng hợp: 340 passed, 11 skipped; sau chỉnh tổng hợp,
  18 test liên quan canonical/stream/Neo4j passed. Ruff sạch.
- Chưa publish; chưa đánh giá lại mọi quyết định gộp ngữ nghĩa khác trong corpus.

## PLN-001 — Planner tự mở rộng một yêu cầu thành nhiều target

- Sửa prompt open-graph-pattern-v2 và planner-draft-scope-v7: chỉ tách các mục tiêu người dùng
  yêu cầu rõ; không tự thêm cảnh toàn cảnh/chi tiết, ban ngày, bộ phận hoặc đặc điểm.
- Cache của planner open graph dùng đúng prompt open graph để vô hiệu hóa plan cũ khi đổi prompt.
- Thử API thật: câu “ảnh đô thị manor centural park ở hà nội” trả single, 1 target, không thêm
  chi tiết; câu yêu cầu toàn cảnh và bên trong nhà mẫu trả 2 target.
- Câu đối chứng “ảnh mặt tiền màu đỏ có cửa kính” giữ 1 target nhưng code gán multi-hop vì
  pattern có nhiều cạnh. Sai lệch nhãn này còn tồn tại, chưa sửa trong thay đổi prompt tách target.
- Fixture: tests/fixtures/planner-target-scope-cases.jsonl. Kết quả thật:
  var/verification/planner-target-scope/results.json. Một lượt mỗi câu, chưa đánh giá độ ổn định nhiều lượt.
