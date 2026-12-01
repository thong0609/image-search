from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RetrievalSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IMAGE_SEARCH_RETRIEVAL_", env_file=".env", extra="ignore"
    )

    qdrant_collection: str = "image_search_siglip2_v1"

    top_k: int = Field(default=100, ge=1)
    candidates: int = Field(default=100, ge=1)
    # Thêm nhánh vector tên + mô tả vào hybrid; cần image-search-qdrant --sync-text.
    text_vectors: bool = False
    rrf_k: int = Field(default=60, ge=1)
    # Số ảnh mỗi mục tiêu ở chế độ danh sách; số lượng trong câu không cắt danh sách.
    list_size: int = Field(default=20, ge=1, le=100)
    # Ảnh "khớp" khi metadata phủ ít nhất tỷ lệ IDF này của câu; còn lại là "gần giống".
    # Hiệu chỉnh 2026-11-30 (bỏ từ đệm): 0.75 bắt 25.2% câu có đáp án, 5.6% câu không có trong kho.
    keyword_match_coverage: float = Field(default=0.75, gt=0, le=1)
    default_count: int = Field(default=10, ge=1, le=100)
    # Số nơi ứng viên giữ lại làm bằng chứng; ảnh chỉ lấy từ nơi đứng đầu.
    bridge_hypotheses: int = Field(default=3, ge=1, le=10)
    bridge_images: int = Field(default=3, ge=1, le=10)
    # Nơi graph xác nhận thắng nơi chưa rõ vị trí nếu kém điểm đầu không quá tỷ lệ này.
    bridge_margin: float = Field(default=0.1, ge=0, le=1)
    # Câu không có kế hoạch: tìm thêm trong N nơi của các ảnh đầu (ảnh đích thường cùng nơi
    # với ảnh chứa manh mối). 0 là tắt.
    place_expansion: int = Field(default=0, ge=0, le=5)
    # Bỏ mở rộng khi câu đã gọi tên nơi đứng đầu: tỷ lệ từ của tên (trước ngoặc) có trong câu.
    place_named_coverage: float = Field(default=0.75, gt=0, le=1)
    # Số ảnh đầu của tìm cả câu giữ nguyên vị trí trước khi xen ảnh trong nơi.
    place_keep: int = Field(default=0, ge=0, le=100)
    # Bỏ mở rộng khi nơi đứng đầu đã có từ chừng này ảnh trong top 10 (đã được phủ).
    place_covered: int = Field(default=3, ge=1, le=10)
    # Cross-encoder xếp lại các ảnh đầu mỗi nhóm; rỗng là tắt.
    rerank_model: str = ""
    rerank_top: int = Field(default=20, ge=2, le=100)
    rerank_threads: int = Field(default=4, ge=1, le=64)
