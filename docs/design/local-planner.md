# Planner local thử nghiệm

Bật bằng `IMAGE_SEARCH_PLANNER_LOCAL_MODE=heuristic`; mặc định `off` giữ planner LLM.
Cần restart backend sau khi đổi cấu hình. Website search và playground đều dùng bộ quy tắc;
playground không dùng cache LLM như trước. Các câu không được quy tắc hỗ trợ tiếp tục gọi LLM.

Bộ quy tắc `heuristic-v2` chuẩn hóa Unicode NFC, khoảng trắng/dấu phẩy và dùng bản chữ
thường bỏ dấu để đối chiếu; vẫn giữ nội dung tìm kiếm có dấu. Nhận các cách nói yêu cầu
như “cho mình xem”, “một ảnh”, “được không?”, phân biệt câu hỏi với phủ định thực sự.

Tên/alias lấy từ snapshot graph đang hoạt động, không lấy từ benchmark. Thử tên đầy đủ
trước khi tách “và” hoặc danh sách, để giữ tên chứa liên từ và địa chỉ có dấu phẩy.
Nhận một tên trong câu khi phần còn lại thuộc nhóm mô tả cảnh đã hỗ trợ; giữ mô tả đó
trong search_text. Không tự gán tỉnh/thành thành phạm vi hoặc coi mọi câu ngắn là single.

Tên sai chính tả chỉ được nối bằng RapidFuzz ratio > 90, chênh ít nhất 8 điểm giữa hai
entity tốt nhất. Alias được gom theo entity trước khi so điểm. Không đổi số địa chỉ,
không fuzzy tên quá ngắn, không dùng partial/token-set match để bỏ qua điều kiện thừa.
Tên mơ hồ, phủ định, quan hệ chưa hỗ trợ và mô tả nhận diện nơi chưa có tên chuyển sang LLM.
Các mẫu nhiều mục tiêu hỗ trợ: tên A và tên B, danh sách phân cách dấu chấm phẩy có
“mỗi nơi/mục”, hai cảnh dùng chung tên ở cuối hoặc “Với <tên>, tìm ảnh … và ảnh …”.
Không mặc định “hoặc/hay/với/cùng” hay dấu phẩy là yêu cầu nhiều ảnh.

Heuristic tạo QueryDraft rồi dùng compile_plan hiện có, không đổi schema API.
Không thêm Redis/Gemini; fallback giữ planner OpenAI theo cấu hình hiện tại.

Đo riêng heuristic trên toàn bộ dev, không gọi LLM, embedding hay retrieval:

```bash
uv run python scripts/evaluate_local_planner.py \
  --queries var/benchmark-v2-completed-v1/queries.jsonl \
  --output-dir var/heuristic-v2/dev-run
```

Lượt đo v2 trên catalog đã publish: 174/230 câu được nhận (75,7%), gồm 102/125 single,
72/74 multi-target, 0/31 multi-hop. V1 trên cùng catalog nhận 20/230 (8,7%).
Không có khác nhãn query_type trong các câu v2 nhận; chưa phải đánh giá đầy đủ ngữ nghĩa
hay retrieval. P90 quyết định local khoảng 3,4 ms, không gồm nạp dữ liệu, kiểm tra snapshot,
LLM, embedding, retrieval hoặc HTTP. Đây là kết quả trên dev dùng để phát triển quy tắc,
không phải kết quả độc lập trên test và không xác nhận SLA end-to-end 500 ms.
Artifact: `var/verification/heuristic-v2-dev/` (before/after, dữ liệu và báo cáo).

Search trả thêm `planner` (route, reason, version, cached) và `timing_ms`. Thời gian queue/preparation,
embedding/retrieval tính ms. Các span `graph_ms`, `qdrant_ms`, `qdrant_filter_ms`, `bm25_ms`,
`fusion_ms`, `embedding_ms` nằm bên trong tổng service; không cộng tất cả span để tính tổng.
`request_ms` đo handler API, gồm đọc/ghi snapshot và hydrate metadata, trước serialize/HTTP transport.

Đánh giá offline bằng plan LLM đã lưu, không gọi API trả phí:

```bash
HF_HUB_OFFLINE=1 uv run python scripts/evaluate_heuristic.py \
  --queries var/benchmark-v2-completed-v1/queries.jsonl \
  --answers var/benchmark-v2-completed-v1/answers.jsonl \
  --plans var/evaluation-v2-completed-v1/plans.jsonl \
  --output-dir var/heuristic-v1/dev-run --split dev --workers 1 4 --website
```

Dùng thư mục output mới. `--website` dùng active index và visibility SQL; không ghi search snapshot.
`--rounds` mặc định 1, tăng khi đo độ ổn định. Chốt quy tắc trên dev trước khi đánh giá test.
Báo cáo gồm phân tuyến, chất lượng theo họ ý định, latency replay đo thật và ước lượng cộng thời gian
LLM lịch sử. Ước lượng lịch sử không phải phép đo HTTP end-to-end mới, nhất là khi tải đồng thời:
replay bỏ thời gian chờ LLM nên mô phỏng đến retrieval khác thực tế. Chỉ đo HTTP trên tải mục tiêu
mới có thể xác nhận SLA p90 ≤ 500 ms. Không dùng kết quả replay để tuyên bố đạt SLA.

Có thể thêm `--baseline-predictions` trỏ tới predictions.jsonl của lượt baseline và
`--timing-limit 12` để chạy lại chất lượng toàn split chỉ trên những câu đổi plan, đồng thời
đo timing trên mẫu ngẫu nhiên seed 42. Baseline phải cùng index, metadata, graph và plans;
visibility phải bằng toàn corpus. Mẫu timing nhỏ chỉ là smoke đo tốc độ, không xác nhận SLA.

## Kết quả thử ban đầu trên dev

230 câu: 20 câu đi heuristic (8,7%), 210 câu fallback. Không thấy sai query_type trong 20 câu
được nhận. So chất lượng theo họ ý định, không có chỉ số giảm; nhóm canonical multi-target
Recall@10 tăng 0,000312 và nDCG@10 tăng 0,000561; các nhóm còn lại không đổi. Đây là kiểm tra
trên dev, chưa phải đánh giá test độc lập. Tập test chưa dùng để chỉnh quy tắc.

Timing smoke chỉ 12 câu lấy ngẫu nhiên seed 42, một vòng, trên máy hiện tại:

| Tuyến replay | P90, 1 request | P90, 4 request đồng thời |
|---|---:|---:|
| Plan LLM đã lưu | 971 ms | 3.193 ms |
| Heuristic + fallback plan đã lưu | 834 ms | 3.284 ms |

Hai dòng đều loại thời gian gọi LLM; có SQL chuẩn bị, embedding, retrieval và chờ khóa.
Không được diễn giải chênh lệch nhỏ này thành heuristic nhanh hơn/chậm hơn: mẫu nhỏ và đo nối tiếp.
Phần lớn câu trong mẫu vẫn dùng plan LLM đã lưu. Chưa đạt SLA 500 ms ngay cả khi bỏ thời gian LLM.

Trong lượt tuần tự baseline, p90 embedding khoảng 312 ms, Qdrant filtered_ids khoảng 491 ms;
ở tải 4, p90 chờ khóa khoảng 2.307 ms. Các p90 thuộc những request khác nhau nên không cộng chúng.
Đây là các điểm cần ưu tiên đo/tối ưu tiếp. Số đo chưa bao gồm HTTP, serialize và ghi search session.
Artifact chi tiết: var/heuristic-v1/dev-final/{run,report}.json, routes.jsonl và predictions.

Chưa chọn hoặc huấn luyện model pretrained local, chưa hỗ trợ thêm phủ định/multi-hop bằng local,
chưa bật heuristic mặc định và chưa xác nhận SLA trên tải sản xuất. Giả định đo trên máy hiện tại,
1 và 4 request đồng thời. Phạm vi lượt này là triển khai thử giai đoạn đo và heuristic bảo thủ.

## Context graph của nhánh LLM (v3)

Planner xếp hạng node bằng độ phủ token có trọng số theo độ hiếm và gom bằng chứng theo
source entity từ metadata đang publish. Chọn 12 node gợi ý, mở rộng tối đa 3 lượt và
64 cạnh; gửi tên, định nghĩa quan hệ và triple thật. Không gửi toàn graph, không gọi
embedding/LLM bổ sung để chọn context. Source record chỉ dùng làm provenance trong bộ nhớ,
không thêm node nguồn vào graph. Context vẫn là một phần dữ liệu, có thể bỏ sót quan hệ.

Output LLM thêm `scope_description` và `unresolved_conditions`. `image_text` là ảnh đích;
pattern chỉ giải điều kiện nhận diện nơi chứa ảnh. Khi model báo điều kiện chưa xử lý,
hoặc có scope_description nhưng không có pattern, code từ chối plan bằng ValueError,
ghi điều kiện vào diagnostics khi có. API hiện dùng xử lý lỗi planner sẵn có; chưa có
màn hình riêng giải thích các điều kiện này. Kiểm tra này không phát hiện được trường hợp
model tự bỏ cả scope_description lẫn unresolved_conditions.

Thử trực tiếp Luna 6: câu nhân viên cho hươu ăn tại công viên có cổng sắt trắng, biển hiệu
vàng trả pattern đủ 5 cạnh, graph resolved một nơi; câu Manor Central Park vẫn single.
Lượt đầu đã chặn một plan thiếu điều kiện, sau đó làm rõ prompt về scope và chạy lại.
Đây là smoke test hai câu, chưa chứng minh cải thiện toàn dev hoặc độ ổn định nhiều lượt.
Artifacts: `var/verification/planner-context-v3/` (input, response, plan, graph result).

## Biên dịch điều kiện bằng code (v4, thử nghiệm)

Khi output còn `unresolved_conditions`, thiếu pattern hoặc pattern không liên thông/trùng
node ID, planner thử `ScopeCompiler` trên snapshot graph đã publish. LLM vẫn phân tích
ảnh đích và mô tả nơi; code chỉ sửa được phần có ngữ pháp hỗ trợ đầy đủ. Compiler giữ
index trong RAM theo graph instance, không gọi model/embedding thêm và không sửa graph.

Phạm vi hiện hỗ trợ là `<loại nơi> có <bộ phận + thuộc tính> và <bộ phận + thuộc tính>`.
Thuộc tính lấy từ giá trị và cạnh thật của registry (màu, vật liệu, hình dạng, kích thước,
trạng thái thi công, kiểu mái). Code kiểm tra mọi thuộc tính trên cùng bộ phận, lần theo
cạnh chứa/bộ phận tối đa 3 cạnh về cùng nơi, kiểm tra provenance cùng source entity,
rồi tự cấp ID và nối pattern. Không suy cạnh từ tên của bộ phận. Không gán một tên nơi
cụ thể chỉ vì nó đứng đầu danh sách. Nếu nhiều nơi có cùng cấu trúc, pattern vẫn để
phép truy vấn trả tất cả; cấu trúc chứa khác nhau thì báo mơ hồ. Giới hạn 256 ứng viên,
8 node/8 cạnh của schema hiện hành; vượt giới hạn được báo, không cắt mất điều kiện.

Mọi từ/chi tiết chưa hiểu, điều kiện bổ sung không được scope bao phủ, thiếu bằng chứng
hoặc thiếu cạnh nối đều giữ lỗi. Tên nơi cụ thể do LLM trả không bị tự bỏ để nới phạm vi.
Các điều kiện về vị trí địa lý, phủ định, so sánh và quan hệ phức tạp chưa được compiler
này hỗ trợ. Không hứa rằng mọi điều kiện bằng tiếng Việt đều tự biên dịch được.
Diagnostics thêm `condition_compilation` theo target, gồm trạng thái, lý do, yêu cầu đã
phân tích và điều kiện còn lại. Pattern do code tạo dùng registry đầy đủ, không bị giới
hạn vào 64 cạnh gửi model. Nhánh LLM tự tạo pattern vẫn chỉ dùng quan hệ đã gửi.

Kiểm tra trên graph thật: “công viên có cổng sắt trắng và biển hiệu vàng” được compiler
chuyển thành pattern và khớp một nơi. Thêm “uốn hoa văn” bị từ chối, không bỏ thuộc tính.
Phát lại 23 output lỗi của lượt 31 multi-hop dev: chưa khôi phục hoàn toàn câu nào;
ngữ pháp phức tạp và các chi tiết còn thiếu vượt phạm vi compiler này. Không gọi API
trong phép phát lại. Đây là bước thử nghiệm, chưa giải quyết nhóm multi-hop dev.
Artifact: `var/verification/condition-compiler/`.

## Nhánh tìm kiếm local qua bằng chứng graph (thử nghiệm)

`planner/local_graph.py` cung cấp bộ tách scope có mô tả và bộ xếp hạng nơi. Vector node
SigLIP2 lấy từ registry Qdrant đã publish, BM25 chạy trong RAM trên triple/định nghĩa
quan hệ. Hai nhánh gom theo source entity trước khi RRF; cạnh LOCATED_IN/PART_OF được
đi tối đa 2 bước để mở rộng provenance, không đi qua node màu chung. Điểm không chứng
minh mọi điều kiện đúng: mọi ứng viên đều unverified, không tự chọn là verified.

```bash
HF_HUB_OFFLINE=1 uv run python scripts/evaluate_local_graph.py \
  --output-dir var/local-graph/dev-new
```

Script chỉ dùng dev và index đang publish, không gọi LLM, không tạo collection, không
thay active config hay website. Nó giữ heuristic v2 cho câu đã hỗ trợ; các câu còn lại
xếp hạng nơi bằng text scope nếu tách được, nếu không giữ nguyên câu. Lấy 3 nơi đầu
để lọc hybrid ảnh, trả tối đa 20 ảnh/nhóm. Không có bộ tách nhiều mục tiêu mới cho nhánh
fallback. Có chẩn đoán top-5 graph cho cả các câu heuristic đã xử lý. Encoder SigLIP2
chưa được chứng minh là lựa chọn tốt cho text-to-text; vector registry chỉ có tên node.

Lượt dev 230 câu, tuần tự một lượt: multi-hop đúng nơi top-1 15/31, top-5 26/31;
ảnh đúng xuất hiện top-20 ở 19/31. P90 multi-hop 221 ms, toàn bộ 230 câu 373 ms.
Không gồm HTTP/hydration/session writes/startup hoặc visibility của người dùng; chưa
xác nhận SLA website. Script còn encode chẩn đoán dư và chạy registry search cả câu
heuristic để đo độ phủ; đây là kết quả thử nghiệm, chưa tối ưu luồng chính.
Metric ảnh trong artifact dùng trung bình theo câu, không cùng phép gộp theo intent của
báo cáo cũ; không so trực tiếp. Place hit chỉ cần một nơi đúng, không phải đủ mọi mục tiêu.
Ba câu thiếu gold nơi do ảnh nhãn không còn trong active corpus, không tính place hit.
Artifacts: `var/verification/local-graph-dev/{results.jsonl,report.html,report.json}`.
Chưa thay planner mặc định của website. Cần cải thiện xếp hạng scope và tách câu trước
khi xem xét dùng thay nhánh LLM. Không train model hay dùng API trả phí ở lượt này.

## Dependency parser experiment (separate from serving)

Branch `experiment/dependency-graph-planner` adds optional `syntax-planner` dependencies
(Stanza 1.12.0), `syntax_experiment.py` and a standalone evaluator. Serving does not
import Stanza. Models stay under `var/models/stanza`; dependency graphs stay in RAM or
ignored evaluation output, never in the production Neo4j graph.

Setup:

```bash
uv sync --extra baseline --extra planner --extra syntax-planner
uv run --extra syntax-planner python -c "import stanza; stanza.download('vi', model_dir='var/models/stanza', package='default_fast', processors='tokenize,pos,depparse')"
uv run --extra baseline --extra planner --extra syntax-planner python scripts/evaluate_dependency_planner.py --output-dir var/verification/dependency-new
```

Pipeline uses CPU, 4 Torch threads, `default_fast` (no character LM), identity lemmas,
no model downloads during evaluation. Unicode accents are retained for syntax mentions;
removing them confuses cổng with công in công viên. Phrase matching retains ambiguous
mentions instead of picking one. Registry aliases are exact, accent-sensitive diagnostic
matches. No fuzzy/NER claim is made. `schema_paths` enumerates bounded directed paths
on supplied semantic signatures; it is not yet used against the untyped production graph.
All paths remain candidates; existence of a path is not proof of query meaning.

31 dev queries were parsed. Hand annotations currently cover 13 attribute attachments
across 6 queries, supplying subject mentions to isolate attachment behavior. This is
not an end-to-end score and not an annotation of all 23 intent groups. The corrected
experiment attached 11/13 correctly; initial accent-folded matching scored 8/13.
CPU parser p50/p90/p95 were 75/96/99 ms after warmup, startup 3.6 seconds. Matching,
graph execution and image retrieval are excluded from these parser timings. No paid
calls or DB writes. Results and full token/dependency traces:
`var/verification/dependency-planner-v2/report.html`.

Remaining work before any serving trial: expand independent annotations to all intent
groups; evaluate entity/target/scope extraction without gold mentions; curate a semantic
type overlay with unknowns and relation signatures; evaluate schema-path disambiguation.
No types are inferred into the production graph automatically and no unsupported graph
facts are added. Parser quality alone does not establish multi-hop retrieval quality.
