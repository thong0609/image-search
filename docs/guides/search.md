# Chạy tìm kiếm

Cách hoạt động ở [luồng tìm kiếm](../design/search-pipeline.md). Cần Qdrant đã có index và Neo4j đã
nhập graph cùng snapshot; runtime không đọc CSV/JSONL nguồn. Tìm kiếm không gọi API bên ngoài.

```bash
uv sync --frozen --extra baseline --extra planner
docker compose --profile graph up -d qdrant neo4j
```

## Planner

Cấu hình trong `.env`, đổi xong cần khởi động lại backend:

- `IMAGE_SEARCH_PLANNER_LOCAL_MODE=heuristic`: bộ luật tách mục tiêu và nơi chứa
  ([planner local](../design/local-planner.md)). `off`: luôn tìm cả câu.
- `IMAGE_SEARCH_PAPER_FALLBACK=true`: khi bộ luật không lập được kế hoạch, nhánh phân tích cú pháp
  chạy song song với tìm cả câu và xếp lại kết quả theo nơi tìm được. Cần
  `uv sync --frozen --extra baseline --extra planner --extra syntax-planner` và model Stanza:

  ```bash
  uv run --extra syntax-planner python -c "import stanza; stanza.download('vi', model_dir='var/models/stanza', package='default_fast', processors='tokenize,pos,depparse')"
  ```

- `IMAGE_SEARCH_RETRIEVAL_RERANK_MODEL`: cross-encoder xếp lại ảnh đầu mỗi nhóm; rỗng là tắt.

## Retrieval theo kế hoạch đã lưu

Input là JSONL kế hoạch (`query_id`, `status`, `plan`, `text`).

```bash
HF_HUB_OFFLINE=1 uv run image-search-retrieval <plans.jsonl> --method hybrid --output-dir var/retrieval-new
```

- `--method vector|keyword|hybrid|all`; `--rounds` mặc định 3; `--strict` chỉ trả kết quả đúng kế
  hoạch, không lấp bằng tìm cả câu; `--aliases` nhận JSON alias → danh sách entity ID.
- Mỗi phương pháp có `predictions.jsonl`, `timings.jsonl`, `report.json`, `results.html`.
- Cấu hình `IMAGE_SEARCH_RETRIEVAL_*` và `IMAGE_SEARCH_EMBEDDING_*` trong `.env.example`.
- `IMAGE_SEARCH_RETRIEVAL_TEXT_VECTORS` mặc định `false`. Đặt `true` để thêm nhánh tên + mô tả
  vào hybrid, dùng lại vector câu hỏi SigLIP2. Cần nạp `image-search-qdrant --sync-text` trước; `false` dùng hai nhánh cũ.
  `vector`, `keyword` và baseline tìm cả câu không thêm nhánh text. `run.json` ghi cấu hình bật/tắt
  và `text_metadata` để đối chiếu snapshot.

Đo A/B cùng plan (dùng hai thư mục output mới):

```bash
HF_HUB_OFFLINE=1 IMAGE_SEARCH_RETRIEVAL_TEXT_VECTORS=false uv run image-search-retrieval var/list-v1/v3.jsonl --method hybrid --rounds 3 --output-dir var/text-ab-off
HF_HUB_OFFLINE=1 IMAGE_SEARCH_RETRIEVAL_TEXT_VECTORS=true uv run image-search-retrieval var/list-v1/v3.jsonl --method hybrid --rounds 3 --output-dir var/text-ab-on
uv run python scripts/evaluate_retrieval.py var/text-ab-off --queries var/multihop-v3/queries.jsonl --answers var/multihop-v3/answers.jsonl
uv run python scripts/evaluate_retrieval.py var/text-ab-on --queries var/multihop-v3/queries.jsonl --answers var/multihop-v3/answers.jsonl
```

## Đánh giá

Không gọi API trả phí.

```bash
# Luồng phục vụ (bộ luật + nhánh paper) so với tìm cả câu trên một split.
HF_HUB_OFFLINE=1 uv run --extra syntax-planner python scripts/evaluate_paper_planner.py --output-dir var/paper-new --split dev
# Chỉ bộ luật: tỷ lệ câu lập được kế hoạch, không embedding hay retrieval.
uv run python scripts/evaluate_local_planner.py --queries <queries.jsonl> --output-dir var/heuristic-new
# Chất lượng và độ trễ của một lượt retrieval đã chạy.
uv run python scripts/evaluate_retrieval.py var/retrieval-new --queries <queries.jsonl> --answers <answers.jsonl>
```

## Giao diện

```bash
HF_HUB_OFFLINE=1 uv run uvicorn image_search.main:app --host 127.0.0.1 --port 8000
cd frontend && npm run dev   # http://127.0.0.1:3000
```

- `/`: nhập câu hỏi, xem lưới ảnh theo từng mục tiêu, bấm ảnh để xem chi tiết và trang nguồn. Câu nằm
  trong URL (`?q=`).
- `/playground`: xem kế hoạch và thời gian từng bước (chỉ admin).
- Model và index nạp khi backend khởi động; `/health/search` báo `ready` khi tìm được. Đăng nhập, quản
  trị và nhập CSV ở [website](website.md).

### API

| Endpoint | Nội dung |
|---|---|
| `POST /v1/search` | `{"query": "..."}`, 1–500 ký tự |
| `GET /v1/images/{id}` | Ảnh gốc trong corpus |
| `GET /v1/images/{id}/thumbnail` | Ảnh thu nhỏ tối đa 640×480, tạo khi cần ở `var/objects/thumbnails/` |
| `POST /v1/playground/run` | Công cụ xem từng bước |

`/v1/search` trả `groups` (mỗi mục tiêu: `label`, `approximate`, `items` gồm `id`, `title`, `caption`,
kích thước, `source_url`, `source_name`), `question` khi cần làm rõ, `planned=false` khi không có kế
hoạch và chỉ tìm bằng nguyên câu. Mỗi ảnh có `match`: `strong` khi thuộc nơi graph đã xác minh (kể cả
nơi nhánh paper tìm được bằng graph) hoặc metadata phủ ≥ `IMAGE_SEARCH_RETRIEVAL_KEYWORD_MATCH_COVERAGE`
(mặc định 0.75) trọng số IDF của câu sau khi bỏ từ đệm ("ảnh", "tìm", "có"...); còn lại `related`.
Ảnh `strong` đứng trước; giao diện chèn vạch "Ảnh gần giống" trước nhóm `related`. Cosine SigLIP2 không dùng
làm tín hiệu vì không tách được câu có/không có trong kho. `plan_cached` giữ để tương thích, luôn
`false`. Lỗi hạ tầng trả 503, không lộ chi tiết. Bộ lọc, phân trang và quyền xem ảnh mô tả ở
[website](website.md).
