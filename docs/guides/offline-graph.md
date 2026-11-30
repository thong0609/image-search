# Graph offline với triples

Cài dependency: `uv sync --frozen --extra baseline --extra planner`.
Cấu hình OpenAI trực tiếp: `OPENAI_API_KEY` (hoặc key riêng `GRAPH_OFFLINE_API_KEY`),
`GRAPH_OFFLINE_MODEL=gpt-6-luna`, `GRAPH_OFFLINE_BASE_URL=https://api.openai.com/v1`.
Tùy chọn: `GRAPH_OFFLINE_MAX_TOKENS=8192`, `GRAPH_OFFLINE_TIMEOUT=180`,
`GRAPH_OFFLINE_RETRIES=1`. Các lệnh offline và worker web dùng endpoint OpenAI chính thức,
reasoning_effort=low. Không đọc SHOPAIKEY_API_KEY. Script pilot ShopAIKey cũ vẫn giữ riêng.
Đổi provider làm thay đổi checkpoint hash, không tái sử dụng kết quả từ provider cũ.
Job đang pause không tự resume; job mới hoặc resume dùng cấu hình OpenAI hiện hành.

```bash
uv run image-search-graph-offline prepare data/input.csv --output var/graph-v2/input.json
uv run image-search-graph-offline extract var/graph-v2/input.json --output-dir var/graph-v2/run --max-requests 10
uv run image-search-graph-offline build var/graph-v2/run/extractions.json --output var/graph-v2/graph.json
uv run image-search-graph-offline stage var/graph-v2/graph.json --output var/graph-v2/staged.json
```

`extract` gọi API trả phí, chạy tuần tự, không giới hạn tổng request mặc định; chỉ áp dụng giới hạn khi truyền --max-requests.
Chạy lại cùng lệnh dùng các batch thành công đã lưu; batch lỗi xem trong `attempts/`.
`usage.json` tổng token thành công; raw attempt giữ usage của output lỗi khi provider có trả.
Chi phí USD để null vì chưa có bảng giá provider xác nhận. Giới hạn request không phải giới hạn USD.
`extractions.json` chỉ ghi khi toàn bộ input hoàn tất.

`build` không gọi API. File `graph.candidates.json` đề xuất đối sánh RapidFuzz, không tự merge.
Có thể build lại với `--decisions var/graph-v2/decisions.json`:

```json
{"entities": {"id-can-gop": "id-chuan"}, "relations": {},
 "definitions": {"id-quan-he": "Bộ phận thuộc đối tượng sở hữu, hướng bộ phận tới chủ thể"}}
```

ID lấy từ graph.json. Merge phải được đối chiếu metadata; scope giữ entity phụ của từng nơi
riêng cho tới khi có quyết định. Loại chưa xác định ghi `unclassified`. Tên thay đổi tạo ID mới
nếu không có quyết định merge; không đoán alias. Quan hệ thiếu định nghĩa giữ chuỗi rỗng.

`stage` cần Qdrant, Neo4j, image index/model SigLIP2 đã có và cấu hình graph hiện hành.
Tạo collection `graph_registry_<generation>`, node OfflineEntity/OfflinePredicate,
cạnh OFFLINE_FACT với provenance record_ids. Mọi query ghi dùng tham số, không nội suy
relationship model trả vào Cypher. Metadata/image vectors cũ không bị thay đổi.
Registry text bị cắt token sẽ báo lỗi. Chạy lại cùng artifact upsert cùng ID.
Lệnh stage chỉ tạo staging; website Publisher kiểm tra rồi chuyển con trỏ phiên bản active.

### Chuẩn hóa với catalog dùng chung

Luồng admin: batch ảnh đã embedding → trích xuất triples → chuẩn hóa ngay batch đó →
stage graph. Không đợi toàn CSV mới chuẩn hóa. Chỉ công bố phiên bản tìm kiếm sau khi
mọi batch đã hoàn tất và được kiểm tra.

1. Nạp catalog từ registry của phiên bản đã publish, cùng graph cũ nếu còn. Giữ ID,
   tên, alias, phạm vi/chủ sở hữu và định nghĩa/hướng quan hệ.
2. Tra ID nguồn và tên/alias chính xác. Tên chung ở hai nơi khác nhau không tự merge.
   Mục khớp tái sử dụng canonical ID và vector, không gọi LLM hoặc encode truy vấn.
3. Chỉ mục chưa khớp mới được embedding để tìm tối đa 5 ứng viên cùng loại trong
   Qdrant. LLM chỉ nhận ứng viên và ngữ cảnh liên quan, chọn ID hoặc null. Không tự
   lấy top-1; ID ngoài tập ứng viên bị từ chối. Không có ứng viên thì tạo ID mới.
4. Ghi ID/alias đã chấp nhận vào catalog làm việc ngay để batch sau sử dụng; lưu
   mapping và quyết định để tiếp tục sau restart. Catalog làm việc tách theo job và
   phiên bản nền; job khác chỉ nhìn thấy dữ liệu đã publish. Worker nhập được tuần tự hóa.
5. Stage và publish tái sử dụng vector canonical, không embedding lại toàn registry.

Graph cũ chưa có vector registry được lập chỉ mục cục bộ một lần khi cần tìm ứng viên;
không gọi LLM cho bước chuyển đổi này. Registry vẫn tạm dùng SigLIP2 đã pin của index ảnh,
chưa có số đo xác nhận chất lượng semantic matching.

CLI resolve dùng cùng catalog đang active trong PostgreSQL/Neo4j/Qdrant như website:

```bash
uv run image-search-graph-offline resolve var/graph-v2/graph.json --output-dir var/graph-v2/resolve
uv run image-search-graph-offline stage var/graph-v2/resolve/normalized.json --output var/graph-v2/normalized-staged.json
```

Không cần stage toàn bộ graph trước resolve hoặc truyền file candidates. Output là
normalized.json chứa canonical ID; không đưa ngược qua build bằng quyết định kiểu cũ.
CLI vector-candidates và build --decisions là công cụ khảo sát cũ, không phải đường
chuẩn hóa của admin/resolve hiện tại. Checkpoint resolve cũ được giữ để đối chiếu,
không tự áp dụng các quyết định chỉ gộp nội bộ file vào catalog mới.

## Nhiều file và nhiều worker

```bash
uv run image-search-graph-offline extract-many data/a.csv data/b.csv --output-dir var/graph-multi --workers 16 --max-requests 1000 --max-tokens 8192
# --mode rules: không gọi LLM, không cần key; --mode hybrid: luật + LLM schema đóng.
uv run image-search-graph-offline extract-many data/a.csv --output-dir var/graph-rules --mode rules
```

Lấy approve=yes, nhóm từng entity trong từng file, tối đa 8 record/9.000 ký tự mỗi batch
(có thể chỉnh bằng --max-records, --max-chars). Record ID được thêm namespace tên file;
source_record_id giữ ID dòng gốc. Các file được xen kẽ khi xếp lịch. Không chạy hai tiến
trình trên cùng output-dir. `inputs.json` lưu đường dẫn/hash CSV và metadata gửi model.

Mỗi worker chỉ có một request đang chạy. Retry API lỗi HTTP hoặc kết nối chờ 2, 4, 8, 16…
giây theo số lần thử của batch; Retry-After dạng số lớn hơn được tôn trọng. Tối đa 10 attempt
mỗi batch. Một HTTP 200 reset bộ đếm lỗi API liên tiếp chung cho tất cả worker.
Đủ 10 lỗi API liên tiếp thì circuit breaker giữ trạng thái pause, kể cả request đang chạy
sau đó thành công. Không gửi thêm request/retry; các request đang bay được chờ hoàn tất.
Nếu một batch trả output không hợp lệ 3 lần, dừng riêng với reason repeated_invalid_output.
Giới hạn request bao gồm retry và được kiểm tra dưới khóa dùng chung cho các worker.

Theo dõi `tracking.html` (tự refresh 5 giây), `progress.json`, `events.jsonl` và log stdout.
Tracking hiển thị state, từng file, record/batch đã xong, in-flight, retry-waiting, lỗi, token
(gồm attempt lỗi nếu provider trả usage), triples, thời gian và ETA ước lượng. Token tracking
được giữ tích lũy qua các lần resume cùng thư mục, không cộng lại usage từ cache.
`request_seconds` là tổng thời gian chờ HTTP, có thể lớn hơn thời gian thực vì chạy song song.
Tạo file `PAUSE` trong output-dir để tạm dừng thủ công. Xóa PAUSE và chạy lại cùng lệnh để
resume, dùng checkpoint thành công, reset bộ đếm circuit cho lượt mới. Không tự resume sau pause.
Chỉ khi mọi batch hoàn tất mới xuất extractions.json để build. Lượt extract-many chỉ trích xuất;
chuẩn hóa và stage dùng các lệnh tương ứng phía trên.

### Timeout ghi Qdrant

`IMAGE_SEARCH_QDRANT_WRITE_TIMEOUT=60` điều khiển timeout client cho worker nhập dữ liệu,
encoder dùng trong graph offline, index ảnh và sync metadata/text. Có thể tăng khi tạo collection
hoặc ghi artifact lớn chậm. Client tìm kiếm/readiness online giữ timeout 3 giây.
Đổi biến này cần khởi động lại worker; không xóa checkpoint và không tự retry job failed.

Luồng web hiện không giới hạn tổng request; không dùng cấu hình max_requests cũ trong job.
CLI cũng không có trần mặc định. Việc bỏ trần không tự chạy lại job đã pause và không thay đổi
ngưỡng dừng sau 10 lỗi API liên tiếp.

Chuẩn hóa dùng số worker đã chọn (mặc định 16) để gọi API song song trong mỗi nhóm
entity/relationship của batch. Coordinator ghi catalog tuần tự và kiểm tra lại ứng viên
trước commit; tập ứng viên thay đổi được đối chiếu lại. Số request đồng thời có thể thấp
hơn cấu hình khi batch ít mục, đang embedding hoặc cần kiểm tra lại catalog.


Staging theo job: mọi batch dùng chung collection `graph_canonical_work_<job>_<base>`
và một collection metadata của catalog, không tạo `graph_registry_*` cho từng batch.
Neo4j upsert vào cùng generation `import:<catalog collection>`; record_ids được gộp
không trùng khi replay. Checkpoint JSON theo batch không lưu vector. Publisher mới tạo
snapshot Qdrant/Neo4j hoàn chỉnh và kiểm tra trước khi chuyển active. Các collection
batch do phiên bản cũ tạo chưa được tự xóa; cần kiểm kê trước khi dọn.

### Hàng đợi giữa các bước (29/11/2026)

Luồng web chạy gối đầu: tải ảnh → hàng đợi embedding → trích xuất → hàng đợi chuẩn hóa
→ hàng đợi staging Neo4j. Mỗi hàng đợi chứa tối đa 32 batch đang chờ để giới hạn RAM;
khi đầy, bước trước chờ chỗ trống, không đợi toàn bộ CSV. Một coordinator sở hữu catalog
và encoder chuẩn hóa; các request quyết định ngữ nghĩa bên trong batch dùng cấu hình workers.
Ghi graph có consumer riêng, không chặn điều phối trích xuất hoặc chuẩn hóa khi còn chỗ đệm.

Checkpoint chuẩn hóa được ghi trước staging. Nếu Neo4j lỗi, resume đọc lại checkpoint này,
không gọi trích xuất hay quyết định ngữ nghĩa lại. Lỗi batch thông thường được giữ và các batch
sau vẫn chạy; cuối lượt có lỗi chưa xử lý thì không chuyển sang ready_to_publish.
Pause/cancel và circuit breaker dừng nhận việc mới. Publish vẫn do admin chủ động bấm.

`offline/stages/<step>/<batch>.json` giữ trạng thái, số lần thử/lỗi và thời gian xử lý từng
bước; mỗi lần cập nhật chỉ ghi checkpoint của batch đó. Trích xuất giữ ledger riêng trong
`stream-extract/batch-progress/`, request/usage tích lũy trong progress.json và bằng chứng
API trong attempts/. UI phân biệt tiến độ bản ghi, request đang đợi retry và lỗi đã gặp.
Các lượt cũ không có tracking theo bước sẽ có số liệu từng bước khi được chạy tiếp;
không suy diễn thời gian lịch sử chưa được ghi lại.
