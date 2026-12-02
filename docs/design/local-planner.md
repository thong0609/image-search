# Planner local

Bật bằng `IMAGE_SEARCH_PLANNER_LOCAL_MODE=heuristic`; `off` luôn tìm cả câu.
Cần restart backend sau khi đổi cấu hình. Website search và playground đều dùng bộ quy tắc.
Câu bộ quy tắc không lập được kế hoạch được tìm cả câu, kèm nhánh paper khi
`IMAGE_SEARCH_PAPER_FALLBACK=true` (xem [tích hợp vào luồng phục vụ](#serving-integration-structured-fallback)).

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
Tên mơ hồ, phủ định, quan hệ chưa hỗ trợ và mô tả nhận diện nơi chưa có tên không được lập kế hoạch.
Các mẫu nhiều mục tiêu hỗ trợ: tên A và tên B, danh sách phân cách dấu chấm phẩy có
“mỗi nơi/mục”, hai cảnh dùng chung tên ở cuối hoặc “Với <tên>, tìm ảnh … và ảnh …”.
Không mặc định “hoặc/hay/với/cùng” hay dấu phẩy là yêu cầu nhiều ảnh.

Heuristic tạo QueryDraft rồi dùng compile_plan hiện có, không đổi schema API.

Đo riêng heuristic trên toàn bộ dev, không embedding hay retrieval:

```bash
uv run python scripts/evaluate_local_planner.py \
  --queries var/benchmark-v2-completed-v1/queries.jsonl \
  --output-dir var/heuristic-v2/dev-run
```

Lượt đo v2 trên catalog đã publish: 174/230 câu được nhận (75,7%), gồm 102/125 single,
72/74 multi-target, 0/31 multi-hop. V1 trên cùng catalog nhận 20/230 (8,7%).
Không có khác nhãn query_type trong các câu v2 nhận; chưa phải đánh giá đầy đủ ngữ nghĩa
hay retrieval. P90 quyết định local khoảng 3,4 ms, không gồm nạp dữ liệu, kiểm tra snapshot,
embedding, retrieval hoặc HTTP. Đây là kết quả trên dev dùng để phát triển quy tắc,
không phải kết quả độc lập trên test và không xác nhận SLA end-to-end 500 ms.
Artifact: `var/verification/heuristic-v2-dev/` (before/after, dữ liệu và báo cáo).

Search trả thêm `planner` (route, reason, version, cached) và `timing_ms`. Thời gian queue/preparation,
embedding/retrieval tính ms. Các span `graph_ms`, `qdrant_ms`, `qdrant_filter_ms`, `bm25_ms`,
`fusion_ms`, `embedding_ms` nằm bên trong tổng service; không cộng tất cả span để tính tổng.
`request_ms` đo handler API, gồm đọc/ghi snapshot và hydrate metadata, trước serialize/HTTP transport.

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

Script chỉ dùng dev và index đang publish, không gọi API, không tạo collection, không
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
khi xem xét đưa vào luồng phục vụ. Không train model hay dùng API trả phí ở lượt này.

## Dependency parser experiment (separate from serving)

Branch `experiment/dependency-graph-planner` adds optional `syntax-planner` dependencies
(Stanza 1.12.0), `syntax_experiment.py` and a standalone evaluator. Serving uses Stanza only
through the paper fallback. Models stay under `var/models/stanza`; dependency graphs stay in RAM or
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

## Typed dependency and schema pipeline experiments (removed)

`typed_experiment.py`, `schema_planner.py` and `scripts/evaluate_typed_multihop.py`
were parallel prototypes superseded by `planner/paper/`; their results remain under
`var/verification/typed-multihop-dev-*` and `schema-pipeline-*`.

## Semantic graph storage migration

Graph generations now carry real relationship types (for example `HAS_COLOR`,
`PART_OF`) and semantic node labels (`Place`, `Color`, etc.). `OfflineEntity` remains
an additional technical label for the `(generation,id)` uniqueness constraint; it is
not the entity's semantic type. Predicate registry nodes remain registry metadata.
Unknown entity types are explicitly labelled `Unknown`; migration does not infer
missing types or make provisional classifications authoritative.

`graph/offline/semantic.py` validates identifiers before dynamic Cypher construction.
New batches write real types directly and label only their batch nodes. Publish uses
the same writer. Fact IDs, generation, predicate IDs and record provenance are retained;
replaying a batch unions record evidence. The serving adapter checks a generation's
`storage_version=2` and queries registered real relationship types. It can still read
unmigrated generations.

Migration command (new backup directory required):

```bash
uv run python scripts/migrate_semantic_graph.py --output-dir var/verification/semantic-migration-new
```

The migration backs up nodes, predicates and facts before mutation, converts all
existing generations in one transaction, and compares fact identities, endpoints and
properties before commit. It does not re-embed, re-extract, or publish another dataset.
Actual run: `var/verification/semantic-migration-v1/`, 6,904 nodes and 7,792 converted
edges. 1,368 nodes retain Unknown. This migration is storage work, not evidence that
the paper's complete planner has been implemented or that provisional types are correct.

## Paper planner adaptation (`planner/paper/`)

Reproduces Tsampos & Marakakis, *Computers* 14(183), 2025 (Alg.1 dictionary/schema,
Alg.2 dependency pairing, schema and relation validation). Vietnamese image-search
adaptations, all visible in the trace:

- Extraction on Stanza tokens; request words and image words are not entities; tone
  placement unified; folded matching for queries typed without diacritics.
- Relation literals per reviewed group (`relations.py`, ~30 groups over the raw
  predicates). Review table: `scripts/export_relation_groups.py`. Case markers count as
  relation evidence; attribute types (Color, Material, ...) relate implicitly.
- Class literals: a name prefix shared by ≥3 names ("cổng") matches all those names.
- Partial compilation: unvalidated pairs are dropped, the target's component is kept.
  If the strict pattern is empty, constrained nodes must share one record scope.
- Type overlay (`types.py`): reviewed head/attribute rules correct provisional labels in
  the schema and dictionary only (423 nodes on the dev generation, mostly Unknown).
  Cypher matches corrected types by node id; Neo4j labels are not rewritten.
- Place linking (`places.py`): province/city gazetteer plus "(District, Province)" from
  record names; a query place restricts scopes to records whose names/titles state it.
  Several places that do not intersect are united (usually one per target).
- Retrieval: promote already-retrieved images, graph ∩ place first, then the place
  scope; nothing is injected or removed.

Dev result (`var/verification/paper-planner-dev-v7/`, 230 queries, baseline = whole-query
hybrid, nDCG@10): single .444 → .569, multi-target .346 → .467, multi-hop .408 → .409
(robustness .250 → .328). The gain comes from place linking; the graph alone is neutral.
99 queries improve, 9 regress (multi-target lists where only some targets name a place).
Extra latency p50 96 ms / p90 153 ms, one warm pass, baseline timed first.

Paper completeness additions: interrogative pronouns stored on schema nodes, spelling
correction (one edit, accepted only when it completes a known phrase), regex code
entities, ORDER BY for superlatives and default `name` return, chained MATCH-WHERE with
§5.2.10 refinement, user literal file (`--annotations`), automatic schema/dictionary
rebuild when graph content or a reviewed resource changes (snapshot fingerprint), and the
§6 TP/FP/FN evaluation against `tests/fixtures/paper-gold-dev-multihop.json`.

`var/verification/paper-planner-dev-v8/`: retrieval as v7 (multi-target robustness
nDCG .361 → .519). Interpretation on 31 multi-hop queries: P .29, R .08, F1 .12
(paper reports .93 on its domain); triple recall .01, target accuracy .68, place
recall .95. 85% of gold endpoints are extracted; most pairs are then dropped as
type-ambiguous (105) or unvalidated (41) before query construction.

Direction merge (`mapping.resolve`): alternatives visiting the same node types that differ
only by relation or direction become one edge; an edge seen both ways is matched
undirected. `paper-planner-dev-v9/`: type-ambiguous pairs 105 → 21, validated pairs
80 → 164, selected 11 → 55. Interpretation F1 .12 → .23 (P .25, R .21, triple
precision .52, triple recall .06). Retrieval: single robustness nDCG .761 → .794,
multi-hop unchanged (.409 canonical, .333 robustness); 102 better, 9 worse vs baseline.

## Serving integration: structured fallback

When the heuristic planner produces no plan and `IMAGE_SEARCH_PAPER_FALLBACK=true`,
`SearchService.retrieve` starts `PaperFallback.scopes`
in a worker thread, runs whole-query retrieval in parallel, then promotes retrieved
images inside the scope tiers (graph ∩ place, then place, else graph). Nothing is
injected or removed; errors or a timeout (`IMAGE_SEARCH_PAPER_TIMEOUT`, 2 s) keep the
whole-query order. The search response carries `paper_fallback` diagnostics.

Storage: the Alg.1 snapshot (schema, dictionary, type overlay) is stored in Qdrant
(`paper_planner_<generation hash>_metadata`), rebuilt when its fingerprint changes and
held in RAM; schema paths and the dependency graph are computed in memory. No Neo4j or
Postgres writes. Requires the `syntax-planner` extra and Stanza models in
`IMAGE_SEARCH_PAPER_STANZA_DIR`.

`paper-integrated-dev-v1/` (230 dev, nDCG@10, heuristic → integrated): single .772 → .791,
single robustness .808 → .930, multi-target .569 → .569, multi-target robustness .594 →
.602, multi-hop .408 → .409, multi-hop robustness .250 → .333. Heuristic planned 174/230.
Latency p90: fallback queries 433 ms (paper wait p90 60 ms); heuristic-planned queries
644 ms, unaffected by the fallback. `paper-integrated-db-v1/` (50 graph-grounded
questions, all fallback): explicit .607 → .759, implicit .626 → .629, p90 389 ms.

## Retrieval performance (no quality change)

Profiling the heuristic path showed `QdrantVectors.filtered_ids` at ~250 ms per search:
every call recomputed `point_id` (uuid5) for each eligible image and scrolled Qdrant to
filter BM25. Changes: `point_id` is memoized; the indexed `{image_id: entity_ids}` set is
read once per loaded index (payloads are fixed by index/metadata hashes, a new version
is a new engine); an eligible set covering every indexed image no longer sends an id list
(image and record-text stores); identical step/fallback texts are encoded once.
`tests/unit/test_qdrant_filter_cache.py` checks equivalence with the scroll filter.

`paper-integrated-dev-v2/` (230 dev, warm, end to end): nDCG identical to v1 in every
group; latency p50/p90/p99 178/251/321 ms (was 390/627/—). Heuristic-planned p90
644 → 222 ms, fallback p90 433 → 266 ms.
