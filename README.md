# Images-search

Tìm ảnh bằng câu tiếng Việt trên một kho ảnh riêng có metadata (tên nơi, mô tả, nhãn). Ví dụ:
*"ảnh khu chợ có cổng màu đỏ"* hoặc *"mặt tiền cửa hàng A và bên trong cửa hàng B"*.

Cách hoạt động, tóm tắt:

- Bộ luật tiếng Việt tách câu hỏi thành **mục tiêu** (cần ảnh gì) và **nơi chứa** (ở đâu).
- Nơi chứa được xác định qua graph quan hệ trong Neo4j.
- Ảnh được tìm bằng vector SigLIP2 cộng BM25, gộp bằng RRF. Có thể bật thêm cross-encoder để xếp lại.
- Kết quả luôn là danh sách ảnh xếp hạng cho từng mục tiêu. Tìm kiếm không gọi LLM.

Website có trang tìm ảnh, đăng nhập, quản trị tài khoản và kho ảnh, nhập ảnh mới từ CSV, và
playground để xem từng bước tìm kiếm. Chi tiết kỹ thuật:
[luồng tìm kiếm](docs/design/search-pipeline.md).

## 1. Chuẩn bị

| Cần | Phiên bản |
|---|---|
| Python | 3.12 |
| [uv](https://docs.astral.sh/uv/) | bản mới |
| Docker và Docker Compose v2 | để chạy PostgreSQL, Qdrant, Neo4j |
| Node.js / npm | 24.22.2 / 11.19.1 (xem `frontend/.nvmrc`) |

Model chạy trên CPU, không cần GPU. Neo4j được giới hạn khoảng 2,5 GB RAM; model SigLIP2 và PyTorch
cần thêm vài GB.

**Dữ liệu không nằm trong Git.** Cần xin chủ dự án:

- File CSV nguồn, đặt vào `data/`. Cột bắt buộc: `entity_id`, `entity_name`, `leaf_label`,
  `image_url`, `image_width`, `image_height`, `page_url`, `page_title`, `image_domain`, `mo_ta`,
  `approve`. Chỉ dòng có `approve=yes` được dùng.
- Graph đã duyệt `var/graph-manual-v1/graph.json`, dùng ở bước 3.4.

Mọi dữ liệu tải về, model và kết quả chạy đều nằm trong `data/` và `var/`, không commit.

## 2. Cài đặt

```bash
git clone https://github.com/thong0609/image-search.git
cd image-search
cp .env.example .env
uv sync --frozen --extra baseline --extra planner
```

Mở `.env` và đổi các mật khẩu `change-me`:

- `POSTGRES_PASSWORD`: phải trùng với mật khẩu trong `IMAGE_SEARCH_DATABASE_URL`.
- `IMAGE_SEARCH_GRAPH_PASSWORD`: mật khẩu Neo4j, ít nhất 8 ký tự.

Không cần `OPENAI_API_KEY` để cài đặt hay tìm kiếm. Key này chỉ dùng cho chế độ trích xuất graph có
LLM khi nhập CSV (mục 5). Không commit `.env`.

Khởi động các dịch vụ. Tất cả chỉ mở trên `127.0.0.1`:

```bash
docker compose --profile graph up -d postgres qdrant neo4j
uv run alembic upgrade head      # tạo schema PostgreSQL
```

## 3. Nạp dữ liệu lần đầu

Chỉ cần làm một lần. Chạy mọi lệnh từ thư mục gốc repository.

### 3.1. Đọc CSV và tải ảnh

```bash
uv run image-search-baseline prepare data/<nguồn>.csv
uv run image-search-baseline download --limit 20    # thử vài ảnh trước
uv run image-search-baseline download --workers 2   # tải hết; bị ngắt thì chạy lại để tiếp tục
```

### 3.2. Cố định bộ dữ liệu

```bash
uv run image-search-baseline draft --per-type 3
uv run image-search-baseline freeze --csv data/<nguồn>.csv
```

`freeze` ghi manifest `var/benchmark.json`, là danh sách ảnh dùng để lập index. Hướng dẫn gán nhãn
câu hỏi đánh giá nằm trong [dữ liệu và baseline](docs/guides/data-and-baseline.md).

Bước lập index đọc manifest từ `IMAGE_SEARCH_EMBEDDING_MANIFEST`, mặc định là
`var/benchmark-v1/benchmark.json`. Trong `.env`, đổi biến này thành `var/benchmark.json`.

### 3.3. Lập index vector trong Qdrant

```bash
uv run image-search-qdrant
```

Lần đầu lệnh này tải model SigLIP2 vào `var/models/` nên cần mạng. Từ lần sau có thể đặt
`HF_HUB_OFFLINE=1` để chỉ dùng model đã tải. Kiểm tra index tại <http://localhost:6333/dashboard>.

### 3.4. Nạp graph vào Neo4j

```bash
uv run image-search-graph import var/graph-manual-v1/graph.json
uv run image-search-graph check
```

Xem graph tại <http://localhost:7474>. Muốn tự dựng graph từ metadata thì làm theo
[graph quan hệ](docs/guides/graph.md).

### 3.5. Khởi tạo website

```bash
uv run image-search-admin init-key        # khóa ký đăng nhập; chỉ chạy lần đầu
uv run image-search-admin sync-catalog    # đăng ký ảnh trong Qdrant cho website
uv run image-search-admin create-admin --email admin@example.com --name "Quản trị viên"
```

`create-admin` hỏi mật khẩu trong terminal, tối thiểu 12 ký tự. Khóa `var/auth/private.pem` cần
sao lưu riêng và không commit.

## 4. Chạy

Mở hai terminal.

```bash
# Terminal 1: backend API, http://127.0.0.1:8000
HF_HUB_OFFLINE=1 uv run uvicorn image_search.main:app --host 127.0.0.1 --port 8000

# Terminal 2: frontend, http://127.0.0.1:3000
cd frontend
cp .env.example .env.local    # chỉ lần đầu
npm ci                        # chỉ lần đầu hoặc khi package-lock.json đổi
npm run dev
```

Khi khởi động, backend nạp model và index vào RAM, mất khoảng vài chục giây. Trong lúc đó
`/health/ready` trả 503 và giao diện hiện vòng xoay. Khi `/health/search` báo `ready` thì tìm được.

## 5. Sử dụng

Mở <http://127.0.0.1:3000>.

| Trang | Dùng để |
|---|---|
| `/` | Gõ câu hỏi tiếng Việt, xem ảnh theo từng mục tiêu, lọc theo hướng/kích thước, bấm ảnh để xem chi tiết. Ảnh khớp mạnh đứng trước, sau vạch "Ảnh gần giống" là ảnh liên quan. |
| `/login`, `/account` | Đăng nhập bằng tài khoản admin cấp, đổi mật khẩu. Không có đăng ký công khai. |
| `/admin` | Tạo tài khoản, đổi quyền, khóa/mở khóa. |
| `/admin/images` | Duyệt ảnh, gỡ ảnh khỏi kho công khai. |
| `/admin/imports` | Nhập thêm ảnh từ CSV. |
| `/playground` | Xem từng bước của một lượt tìm kiếm và thời gian từng bước (chỉ admin). |

Khách không cần đăng nhập vẫn tìm ảnh được. Xem chi tiết, xem trước và tải ảnh gốc cần đăng nhập.

### Nhập thêm ảnh từ CSV

1. Vào `/admin/imports`, chọn file CSV cùng cột với mục 1, bấm kiểm tra rồi bắt đầu nhập.
2. Chạy worker ở một terminal riêng:

   ```bash
   HF_HUB_OFFLINE=1 uv run image-search-worker
   ```

3. Khi lượt nhập báo **Sẵn sàng công bố**, bấm **Công bố**. Backend tự nạp phiên bản mới, không cần
   khởi động lại.

Nếu bật trích xuất graph, có hai chế độ:

- **Chỉ theo luật** (`rules`): không gọi API, miễn phí. Nên dùng chế độ này nếu không có API key.
- **Lai** (`hybrid`, mặc định trên form): gọi OpenAI API, **có tính phí**, cần `OPENAI_API_KEY`.

Cả hai chế độ đều cần `uv sync --frozen --extra baseline --extra planner --extra syntax-planner` và
model Stanza trong `var/models/stanza`. Chi tiết: [website](docs/guides/website.md).

### Tùy chọn trong `.env`

| Biến | Tác dụng |
|---|---|
| `IMAGE_SEARCH_RETRIEVAL_RERANK_MODEL` | Tên model cross-encoder để xếp lại ảnh đầu mỗi nhóm, ví dụ `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`. Để rỗng là tắt. |
| `IMAGE_SEARCH_PLANNER_LOCAL_MODE` | `heuristic` bật bộ luật tách mục tiêu và nơi chứa; `off` tìm bằng nguyên câu. |
| `IMAGE_SEARCH_PAPER_FALLBACK` | `true` phân tích cú pháp khi bộ luật không lập được kế hoạch. Cần extra `syntax-planner` và model Stanza. |

Đổi `.env` xong thì khởi động lại backend.

## 6. Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| `docker compose` báo thiếu `POSTGRES_PASSWORD` | Chưa tạo `.env`: chạy `cp .env.example .env`. |
| Backend không kết nối được PostgreSQL | Mật khẩu trong `IMAGE_SEARCH_DATABASE_URL` khác `POSTGRES_PASSWORD`. |
| Lỗi tải model khi đặt `HF_HUB_OFFLINE=1` | Model chưa có trong `var/models/`. Chạy `uv run image-search-qdrant` lần đầu khi có mạng. |
| Giao diện xoay mãi | Xem log backend; kiểm tra Qdrant, Neo4j và PostgreSQL đang chạy (`docker compose ps`). |
| Mất toàn bộ dữ liệu | Đừng chạy `docker compose down -v`, lệnh này xóa volume của các dịch vụ. Dùng `docker compose down`. |

## 7. Phát triển và kiểm tra

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest                                      # unit test, không cần dịch vụ
RUN_NEO4J_INTEGRATION=1 uv run pytest              # thêm Neo4j, dùng namespace test riêng
RUN_INTEGRATION=1 uv run pytest tests/integration  # cần PostgreSQL trống đã migrate
cd frontend && npm run lint && npm run typecheck && npm run format:check && npm run build
```

Quy ước đóng góp nằm trong [AGENTS.md](AGENTS.md).

## Cấu trúc

```text
src/image_search/
  main.py, config.py, health.py   ứng dụng FastAPI, cấu hình, readiness
  search.py, playground.py        dịch vụ tìm ảnh, xem từng bước
  api/v1/                         API tìm ảnh, playground, auth, admin, nhập CSV
  planner/                        bộ luật tách mục tiêu/nơi chứa, phân tích cú pháp dự phòng
  retrieval/                      engine, danh sách kết quả, BM25, rerank
  embedding/                      encoder SigLIP2 và index ảnh
  graph/                          dựng graph quan hệ từ metadata, pipeline offline
  baseline/                       dữ liệu, nhãn, baseline tìm cả câu
  adapters/                       Qdrant, Neo4j, PostgreSQL, object storage
  ingestion/, worker.py           nhập CSV, embedding batch và công bố snapshot
  auth/                           xác thực, tài khoản và CLI quản trị
scripts/                          đánh giá retrieval và planner
migrations/                       schema PostgreSQL (Alembic)
frontend/                         Next.js: website và playground
tests/                            unit, integration, fixtures
docs/                             hướng dẫn, thiết kế, đánh giá, kế hoạch
data/, var/                       dữ liệu và artifact local, ngoài Git
```

Tài liệu khác: [mục lục](docs/README.md), [lộ trình](docs/planning/delivery-plan.md),
[kết quả đo](docs/evaluation/results.md).
