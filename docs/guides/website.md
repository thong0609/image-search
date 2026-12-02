# Website local

Website dùng pipeline SigLIP2 + BM25 hiện có, RRF hai nhánh; không bật vector text thử nghiệm.
PostgreSQL giữ tài khoản, trạng thái công bố và snapshot phân trang. Vector và metadata ảnh vẫn ở
Qdrant; Neo4j phục vụ xác định nơi chứa như pipeline đã đánh giá.

## Khởi tạo

```bash
uv sync --frozen --extra baseline --extra planner
docker compose --profile graph up -d postgres qdrant neo4j
uv run alembic upgrade head
uv run image-search-admin init-key
uv run image-search-admin sync-catalog
uv run image-search-admin create-admin --email admin@example.com --name "Quản trị viên"
```

`init-key` chỉ chạy lần đầu, không ghi đè khóa có sẵn. Khóa RSA ở `var/auth/private.pem`, quyền file
0600; giữ ngoài Git và sao lưu riêng. `create-admin` nhập mật khẩu qua terminal, không có mật khẩu mặc
định. `sync-catalog` đăng ký snapshot Qdrant đã kiểm chứng, không mã hóa lại ảnh và không hồi sinh ảnh
đã gỡ. Index khác phải được chuyển qua bảo trì; lệnh từ chối chuyển ngầm.

```bash
HF_HUB_OFFLINE=1 uv run uvicorn image_search.main:app --host 127.0.0.1 --port 8000
cd frontend
npm ci
npm run dev
```

Mở http://127.0.0.1:3000. PostgreSQL giờ là dependency của website. Các lệnh benchmark vẫn có thể
chạy trực tiếp trên Qdrant/Neo4j, không phụ thuộc tài khoản website.

## Các màn hình

- `/`: tìm ảnh, lọc collection/hướng/kích thước, xem thêm kết quả. Query và filters ở URL; ảnh đã chọn
  được giữ khi đi qua đăng nhập. Mỗi mục tiêu vẫn có tối đa 20 ảnh; giao diện tải 10 ảnh mỗi trang.
- `/login`: đăng nhập bằng tài khoản được admin cấp. Không đăng ký công khai.
- `/account`: xem thông tin, đổi mật khẩu và đăng xuất.
- `/admin`: admin cấp tài khoản, đổi role, khóa/mở khóa. Không khóa/hạ quyền admin hoạt động cuối cùng.
- `/admin/images`: duyệt ảnh và gỡ khỏi kho công khai. Gỡ là tombstone SQL, không xóa file hay vector
  vật lý; ảnh bị chặn ở search, thumbnail, preview, download và các trang snapshot tiếp theo.
- `/playground`: công cụ chẩn đoán chỉ dành cho admin.

Khách tìm ảnh/xem thumbnail. Detail, preview và download đều kiểm tra bearer token ở backend. Preview
và download dùng proxy xác thực, không công khai URL file gốc; frontend tạo blob URL tạm thời để hiển
thị/tải xuống. File đã được người dùng tải về không thể thu hồi.

## Token và cấu hình

- Access JWT RS256: 15 phút, giữ trong bộ nhớ frontend.
- Refresh: cookie HttpOnly, SameSite=Strict, Path=/v1/auth; family có hạn tuyệt đối 7 ngày.
- Refresh rotate một lần; reuse thu hồi family. Logout thu hồi ngay cả access token hiện hành.
- Đổi mật khẩu/role/status thu hồi mọi family của tài khoản. PostgreSQL được kiểm tra ở mỗi API bảo vệ.
- Auth cookie endpoints kiểm tra Origin allowlist, JSON và `X-Auth-Request: 1`.
- Local HTTP dùng cookie `refresh_local`; HTTPS phải đặt `IMAGE_SEARCH_AUTH_COOKIE_SECURE=true`
  để dùng `__Secure-refresh`. Cấu hình Origin chính xác qua `IMAGE_SEARCH_AUTH_ORIGINS`.
- Khóa hiện hành có kid `local-v1`; chưa có giao diện xoay khóa. Đổi khóa làm JWT cũ mất hiệu lực.
- Giới hạn login: 10 lượt/phút/IP/process. Pilot local dùng một API process; triển khai nhiều process
  cần rate limit chung tại gateway.

Không đưa JWT vào URL hoặc localStorage. Frontend refresh single-flight trong tab và dùng Web Locks
để phối hợp các tab; không retry refresh sau timeout. Login/logout xóa cache kết quả phía trình duyệt.

## Tìm kiếm và snapshot

POST `/v1/search` nhận query + filters hoặc cursor, không nhận đồng thời. Header `X-Search-Owner` là
chuỗi ngẫu nhiên của tab, dùng ràng buộc snapshot, không dùng cấp quyền ảnh. Cursor có HMAC phía server,
TTL 15 phút; đọc trang sau không gọi planner/encoder lại. SQL lưu ID ảnh/record và thông tin nhóm;
metadata hiển thị lấy từ catalog Qdrant đã nạp. Trang sau kiểm tra lại tombstone.

Filters được áp dụng trước top-K vector/BM25, không chỉ lọc sau khi nhận 20 ảnh. Hướng/kích thước của
ảnh đích không giới hạn ảnh bằng chứng visual bridge; tombstone áp dụng cho cả hai. Collection hiện
có là “Kho ảnh đã duyệt”, không phải ACL hoặc leaf_label.

## Kiểm tra

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
RUN_AUTH_INTEGRATION=1 uv run pytest tests/integration/test_auth.py tests/integration/test_catalog.py tests/integration/test_csv_admission.py tests/integration/test_csv_publishing.py
cd frontend
npm run lint
npm run typecheck
npm run format:check
npm run build
```

Test auth tạo schema PostgreSQL riêng và dọn sau khi chạy, không sửa tài khoản/kho thật. Screenshot
kiểm tra giao diện nằm trong `var/website-review/`.

## Phạm vi còn lại

Nhập CSV qua website và worker batch đã được bổ sung theo phần hướng dẫn bên dưới.
Chưa có crawler, VLM rerank, purge vật lý hoặc giao diện maintenance.
Không coi bản website local hiện tại là hoàn tất toàn bộ FR01–FR18 của PRD hay nghiệm thu mục tiêu
100k–1M ảnh/độ trễ. Các quyết định mới về phạm vi này phải được ghi lại khi người dùng chốt.

## Nhập CSV theo batch

Trang `/admin/imports` nhận CSV UTF-8/BOM theo các cột của dataset hiện có. Chọn file, kiểm tra trước,
chọn collection, rồi bắt đầu nhập. `approve=yes` mới được xử lý. File tối đa 10 MiB/10.000 dòng;
dòng sai được giữ lại với số dòng và lỗi. Có thể đóng trình duyệt; jobs ở PostgreSQL.

Chạy worker ở process riêng:

```bash
HF_HUB_OFFLINE=1 uv run image-search-worker
# Hoặc xử lý một lượt nhập rồi thoát:
HF_HUB_OFFLINE=1 uv run image-search-worker --once
```

Worker tải URL HTTP(S) public, kiểm tra redirect/IP, tối đa 25 MiB/40 megapixel, chỉ JPEG/PNG/WebP
tĩnh. File gốc và checkpoint nằm trong storage_root/imports; thumbnail được tạo khi xử lý. Embedding
microbatch lấy IMAGE_SEARCH_EMBEDDING_BATCH_SIZE (mặc định 8). Dùng đúng model/revision/processor của
index đang phục vụ. Chỉ vector mới được encode; vector cũ sao chép trong RAM sang collection snapshot
mới. Không có file vector NumPy. Snapshot Neo4j giữ quan hệ cũ và thêm liên kết ảnh–entity; entity mới
chỉ có tên/nhãn/liên kết ảnh, không tự tạo quan hệ vị trí hoặc gọi extraction API.

Có một worker ghi tại một thời điểm, bằng PostgreSQL advisory lock. Worker crash giải phóng lock;
job running được tiếp tục ở lần chạy sau. Checkpoint ảnh và staging Qdrant tránh tải/encode lại phần
đã hoàn tất. Graph/Qdrant phải được kiểm tra trước khi đổi active search_configs trong transaction.
Backend nạp lại engine/BM25 khi thấy collection mới; snapshot phân trang cũ hết hiệu lực.

Nhập cùng request id trả lại import_id cũ. Khóa record là entity_id + image_url trong nguồn CSV hiện
hành; dòng trùng hoàn toàn trong file được bỏ qua, trùng khóa khác metadata là lỗi. Khi nhập lại,
metadata không đổi được bỏ qua; metadata đổi được thay ở snapshot mới. Nguồn URL thay byte chỉ được
phát hiện khi record được xử lý lại; CSV y hệt được coi là không đổi, không tự tải lại để kiểm tra URL.
Không hỗ trợ namespace nguồn tùy chọn trong UI ở phiên bản này.

Trang chi tiết có tiến độ từng dòng, tải errors.csv và retry phần lỗi. Lỗi validation cần sửa CSV và
nhập lượt mới. Lỗi tải tạm thời có thể chọn retry; lỗi công bố có thể chạy lại từ staging. Chưa có retry
backoff tự động. Collection snapshot/staging cũ và media checkpoint được giữ để phục hồi, chưa có
cleanup tự động; cần tính dung lượng theo số lượt nhập. Tạo snapshot hiện sao chép toàn bộ vector,
phù hợp kho local hiện tại; chưa kiểm chứng quy mô 100k–1M.

Trong lúc worker xử lý một lượt nhập, tạm chặn ghi kho ảnh mới/gỡ ảnh; các lượt CSV đã nhận vẫn nằm
trong hàng đợi. Gate ghi giữ bền trong PostgreSQL nếu worker crash và được gỡ khi worker tiếp tục
hoàn tất/thất bại có kiểm soát. Search tiếp tục đọc snapshot hiện hành; khi active config đổi, các
snapshot phân trang cũ trả SEARCH_EXPIRED. Có thể có request đang tìm nhận lỗi cần tìm lại tại cutover.

## Chuẩn bị tìm kiếm khi API khởi động

Mặc định API nạp catalog/BM25/graph và SigLIP2 vào RAM ngay khi process khởi động, rồi warmup một lượt
tìm kiếm giống request thật (bộ luật, nhánh paper và rerank khi bật). Warmup không gọi API ngoài
hoặc mã hóa lại kho ảnh. Mỗi process có runtime
riêng. `/health/live` vẫn hoạt động trong lúc chuẩn bị; `/health/ready` trả 503 tới khi runtime sẵn sàng.
`/health/search` trả trạng thái `preparing`, `ready` hoặc `failed`, không lộ chi tiết nội bộ.

Website hiển thị một biểu tượng xoay khi chờ backend; chuẩn bị xong tự hiển thị giao diện mà không có
thông báo thành công. Các API search/playground trả 503 + Retry-After nếu bị gọi trước khi sẵn sàng.
Nếu chuẩn bị thất bại, readiness không báo thành công; kiểm tra cấu hình/dịch vụ và khởi động lại API
sau khi sửa nguyên nhân. `IMAGE_SEARCH_PRELOAD_SEARCH=false` chỉ dùng để tách inference khỏi test.

## Pipeline Luna trên trang nhập CSV

Tại `/admin/imports`, admin có thể chọn nhiều CSV, kiểm tra rồi bắt đầu nhập.
Mỗi file tạo một job PostgreSQL riêng, giữ idempotency key khi gửi lại. Bật
“Trích xuất và chuẩn hóa graph bằng Luna” để chạy pipeline offline hiện có sau khi
ảnh được tải và embedding. Mặc định 16 worker trích xuất; có thể chọn 1–32 và không giới hạn tổng request. Chuẩn hóa dùng các request LLM song song theo cấu hình worker, với một đầu ghi catalog chung.

Chế độ trích xuất (chọn khi tạo job, lưu trong payload `graph.mode`):

- **Lai** (`hybrid`, mặc định): luật tiếng Việt trích trước, LLM chỉ bổ sung fact còn thiếu
  theo tập quan hệ và type cố định; fact không có trong caption/tên bị loại. Có gọi API tính phí.
- **Chỉ theo luật** (`rules`): không gọi LLM ở cả bước trích xuất lẫn chuẩn hóa (chuẩn hóa chỉ
  khớp chính xác). Không cần API key.

Cả hai cần `uv sync --extra syntax-planner` và model Stanza trong `IMAGE_SEARCH_PAPER_STANZA_DIR`;
API từ chối tạo job (422) nếu thiếu model hoặc thiếu key cho chế độ lai. Job tạo trước khi có
chế độ giữ cách trích xuất LLM cũ (`llm`) để resume không đổi checkpoint. Kết quả so sánh:
`docs/plans/rule-based-graph-extraction.md`.

Worker cần `OPENAI_API_KEY` (hoặc `GRAPH_OFFLINE_API_KEY`), `GRAPH_OFFLINE_MODEL=gpt-6-luna` và cấu hình Qdrant/Neo4j
như [hướng dẫn offline](offline-graph.md). Khởi động worker bằng:

```bash
uv run image-search-worker
```

Luồng graph: tải ảnh/embedding → trích xuất → tra catalog/chuẩn hóa → staging chung theo job
→ **Sẵn sàng công bố**. Worker dừng tại đây. Admin bấm **Công bố (Publish)** mới tạo và
kiểm tra snapshot đầy đủ rồi chuyển phiên bản tìm kiếm. Job không bật graph cũng chờ thao tác này.
Nếu graph lỗi hoặc bị pause, chưa được công bố. Nếu còn record tải lỗi, admin có thể công bố
phần đã xử lý; kết quả hiển thị **Hoàn tất, còn bản ghi lỗi**, giữ nguyên chi tiết lỗi.
Publish lỗi thì phải bấm Công bố để thử lại; không trích xuất hoặc embedding lại toàn job.

Trang chi tiết tự cập nhật 3 giây: stage, batch/record, request đang bay/chờ retry, số lỗi,
token, thời gian, lý do tạm dừng. Input/output trích xuất và chuẩn hóa có phân trang 10 batch.
Tài khoản admin mới xem được những thông tin này.

Có nút tạm dừng, **Chỉ tiếp tục**, **Tiếp tục và thử lại lỗi** và hủy.
Chỉ tiếp tục (action=resume_only) giữ nguyên status, attempts và last_error của các
record lỗi; chỉ tiếp tục phần dang dở. Nút thử lại lỗi (action=resume) mới xếp lại
record failed có retryable=true. Retry API chờ 2, 4, 8… giây; 10 lỗi API liên tiếp
thì dừng, chờ request đang bay ghi checkpoint. Giai đoạn công bố không nhận pause/cancel để
tránh can thiệp vào việc chuyển snapshot. Hai chế độ tiếp tục đều giữ checkpoint thành công. Worker crash/restart sẽ lấy lại job running sau khi khóa
PostgreSQL được giải phóng. Pause/cancel được lưu trong jobs.result; trạng thái pause lưu bằng
retry_wait, không cần migration. Job cancelled không tự chạy lại.

Worker và backend phải dùng cùng IMAGE_SEARCH_STORAGE_ROOT. Checkpoint/input/output lưu dưới
`<storage_root>/imports/<job_id>/offline/`; vector vẫn chỉ lưu ở Qdrant. Không chạy hai worker
CLI trực tiếp cùng thư mục artifact của job web. Không tự chạy lại lượt CLI 5 CSV đã pause.

API bổ sung:

- POST `/v1/admin/imports`: form graph_enabled, graph_workers, graph_mode (`hybrid`|`rules`), graph_max_requests.
- POST `/v1/admin/imports/{id}/control`: JSON action=pause|resume|cancel.
- GET `/v1/admin/imports/{id}`: cấu hình graph và tiến độ pipeline lưu trong PostgreSQL.
- GET `/v1/admin/imports/{id}/graph-results?phase=extraction|normalization&offset=0`: audit theo trang.

### Theo dõi theo lượt nhập

Các file được chọn cùng lần upload dùng chung group_id và hiển thị thành một lượt nhập.
Màn hình chính ưu tiên tổng bản ghi, đã xử lý, thành công, lỗi bản ghi, bỏ qua, đang xử lý
và chờ xử lý. Lịch sử cũng theo lượt nhập, không tạo từng thẻ tiến độ file.
Đã xử lý = thành công + lỗi bản ghi + bỏ qua; thành công nghĩa là đã công bố vào kho.
Ảnh unchanged còn chờ graph được tính là đang xử lý, không cộng vào số hoàn tất/bỏ qua.
Ảnh đã chuẩn bị và record đã trích xuất có bộ đếm riêng để quan sát các giai đoạn đang chạy.
Lỗi API khi retry không cộng thành lỗi bản ghi. Số request/token và input/output nằm trong
nhật ký kỹ thuật mở khi cần. Chi tiết mặc định chỉ hiện record lỗi, mỗi trang 50 dòng.
Các job cũ không có group_id vẫn xem được như một lượt riêng. Pause/resume/cancel áp dụng
cho các job có thể điều khiển trong cả lượt; job đang công bố hoặc đã kết thúc được giữ nguyên.

API thống kê: GET `/v1/admin/imports/batches/recent`, GET `/v1/admin/imports/batches/{id}`
(với status và offset), POST `/v1/admin/imports/batches/{id}/control`.

### Công bố graph quan hệ mở cùng ảnh

Cập nhật: graph Luna đã nối với retrieval. Sau staging và kiểm tra, Publisher tạo manifest
Qdrant/Neo4j cho toàn bộ dữ liệu còn hiệu lực rồi công bố pointer open_generation,
registry_collection, open_hash trong search_configs cùng phiên bản ảnh. Nhập lại dữ liệu
unchanged vẫn có thể công bố graph mà không cần tải/embedding lại ảnh. Nếu không có facts hợp lệ,
kho vẫn phục vụ ảnh bằng hybrid và ánh xạ entity hiện có. Trạng thái staging chỉ là bước trung gian;
job hoàn tất đã công bố graph có facts. Search/Playground tự đọc phiên bản mới.

### Gối đầu embedding và trích xuất graph

Worker chuyển record sang hàng đợi graph ngay khi batch embedding đã upsert Qdrant thành công.
Consumer dùng số worker Luna đã cấu hình; producer tiếp tục tải/embedding các batch kế tiếp.
Hàng đợi chờ tối đa 32 batch để không tăng bộ nhớ vô hạn. Registry normalization/công bố snapshot
vẫn chạy sau khi đã thu đủ extraction của lượt nhập; không đưa dữ liệu dở dang vào tìm kiếm.

Ảnh đã staged từ lượt chạy cũ được đưa sang graph trước, không tải hoặc embedding lại.
Ranh giới batch được lưu nguyên tử trong offline/stream-groups.json, checkpoint trong
stream-extract/responses. Resume dùng lại các batch đó, không ghép lại và gọi API trùng.
Retry/request budget và circuit breaker sau 10 lỗi liên tiếp dùng chung cho toàn consumer,
không reset theo batch. Pause/cancel dừng gửi mới và chờ request đang bay lưu kết quả.
Tracking lưu đồng thời images và extraction; images_graph biểu thị hai công đoạn đang gối đầu.

Bộ đếm chính trên web là số đã embedding và đã trích xuất, tăng theo batch ngay khi xong.
Mẫu số loại các dòng bị bỏ qua ngay lúc nhận CSV. Đã công bố hiển thị riêng, không dùng làm
bộ đếm 'thành công' trong khi pipeline đang chạy. Hai bước embedding/trích xuất không cộng lại.

### Không giới hạn tổng request trên admin

Luồng nhập web không đặt trần tổng request cho trích xuất hoặc chuẩn hóa. Đã bỏ trường
graph_max_requests và ô giới hạn request trên giao diện. Các job cũ cũng không áp dụng
max_requests đã lưu. Vẫn giữ backoff và circuit breaker sau 10 lỗi API liên tiếp.
Job đã dừng không tự resume sau thay đổi này. CLI không giới hạn mặc định; chỉ giới hạn
nếu người chạy chủ động truyền --max-requests.

### Giao diện theo luồng offline

Khung tiến độ trình bày 5 bước theo thứ tự: kiểm tra CSV → chuẩn bị ảnh → trích xuất triples
→ chuẩn hóa graph → công bố. Mỗi bước có mô tả, trạng thái và bộ đếm đúng đơn vị.
Bước chuẩn hóa chứa tiến độ embedding registry và số mục đã chuẩn hóa. Màu/trạng thái
phân biệt đang chạy, tạm dừng, đã xong và chờ bước trước. Ảnh/LLM có thể cùng chạy.
Banner trên cùng cho biết đang ở bước nào và dữ liệu đã được công bố để tìm kiếm hay chưa.
Bản ghi lỗi, nút điều khiển, lịch sử và nhật ký kỹ thuật nằm sau khung luồng.


Cập nhật 29/11: trạng thái chờ publish dùng `jobs.status=retry_wait` và
`result.publish_ready=true`; API/UI trả `ready_to_publish`. Chỉ admin gửi action=publish
mới xếp lượt công bố vào worker. Nút Chỉ tiếp tục không thay thế cho việc duyệt publish.
Batch checkpoint giữ nguyên bằng chứng khi loại ảnh hỏng; graph đầu ra chỉ giữ provenance
của record ảnh còn hợp lệ. Original JPEG và thumbnail dùng đường dẫn riêng.

### Theo dõi các bước chạy gối đầu

Trang chi tiết lượt nhập có bảng riêng cho tải ảnh, embedding, trích xuất, chuẩn hóa và
staging: chờ, đang xử lý, thành công, còn lỗi, request chờ retry và lỗi đã gặp.
Lỗi cũ chỉ được giải quyết khi bước đó thành công; đưa lại vào hàng đợi không xóa lịch sử.
Request/token tích lũy giữ qua resume; thời gian request LLM được tách cho trích xuất và
chuẩn hóa. Chúng có thể chạy đồng thời, không cộng các số này làm độ trễ toàn lượt.

Mỗi bước có hàng đợi tối đa 32 batch; đầy hàng đợi thì bước trước chờ chỗ trống.
Không có rào chờ toàn bộ file trước trích xuất, chuẩn hóa hay staging. Chỉ kiểm tra cuối lượt
và Publish cần đủ các batch hợp lệ. Sau cập nhật code cần khởi động lại backend và worker;
việc khởi động lại không thay thế thao tác Tiếp tục/Publish của admin với lượt đang tạm dừng.

### Tự chuẩn bị lại sau Publish

Khi `IMAGE_SEARCH_PRELOAD_SEARCH=true`, backend kiểm tra ID phiên bản active trong PostgreSQL
mỗi giây. Publish ở worker riêng vẫn được phát hiện mà không cần request tìm kiếm.
Backend chuyển `/health/search` sang `preparing`, nạp corpus/BM25/graph mới và warmup retrieval,
rồi mới báo `ready`; giao diện dùng trạng thái này để hiện vòng xoay chuẩn bị.
Nếu phiên bản đổi ngay trước một request, request không được tự nạp model trong luồng tìm kiếm.

Model SigLIP2 đã nạp được dùng lại khi model/revision, preprocessing, libraries, processor hash
và số chiều tương thích. Thay cấu hình encoder thì model được nạp lại trong luồng nền.
Publish và chuẩn bị tìm kiếm là hai trạng thái khác nhau: sau Publish có thể cần chờ vài giây
đến khi backend báo ready. Bước chuẩn bị không gọi API ngoài.
