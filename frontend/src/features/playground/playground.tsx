"use client";

import { useState, type FormEvent } from "react";
import Image from "next/image";
import {
  ArrowDown,
  ChevronDown,
  Images,
  LoaderCircle,
  Search,
  Workflow,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Select, fieldClass } from "@/components/ui/field";
import { Alert, EmptyState, Page, PageHeader } from "@/components/ui/page";
import { RequireAdmin } from "@/features/auth/require-admin";
import { apiRequest, ApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import type { PaperFallback, RunResult, Step } from "./types";

const examples = [
  {
    label: "Một mục tiêu",
    text: "Tìm ảnh về Công viên Thảo Cầm Viên Sài Gòn (Q.1).",
  },
  {
    label: "Nhiều mục tiêu",
    text: "Tìm 2 ảnh về Công viên Thảo Cầm Viên Sài Gòn (Q.1) và 2 ảnh về Chợ Hàn Hải Châu Đà Nẵng.",
  },
  {
    label: "Qua cảnh nhận diện",
    text: "Tìm ảnh quầy bán mũ bên trong khu chợ ở Đà Nẵng có mặt tiền vàng nhạt, mái tam giác viền đỏ và cửa vòm lớn.",
  },
];
const statuses: Record<string, string> = {
  candidate_results: "Đã có ứng viên ảnh",
  execution_error: "Retrieval gặp lỗi",
  fallback_results: "Kết quả gần đúng theo cả câu",
  candidates: "Có ứng viên",
  partial_results: "Có kết quả một phần",
  unsupported_graph_relation: "Chưa hỗ trợ bước nhận diện hoặc quan hệ này",
  unresolved: "Chưa xác định được kết quả",
  no_graph_match: "Không tìm thấy entity thỏa điều kiện graph",
  no_candidates: "Không có ảnh phù hợp trong phạm vi tìm kiếm",
  entity_not_found: "Không tìm thấy entity",
  ambiguous_entity: "Entity chưa xác định duy nhất",
  insufficient_candidates: "Chưa đủ số ảnh yêu cầu",
  needs_clarification: "Cần làm rõ yêu cầu",
};
function statusLabel(status: string) {
  return statuses[status] ?? status;
}
function seconds(ms: number) {
  return `${(ms / 1000).toFixed(2)} s`;
}
const timingLabels: Record<string, string> = {
  planner: "Planner",
  startup: "Nạp dữ liệu / model",
  embedding: "Embedding",
  retrieval: "Retrieval",
  queue: "Chờ lượt",
  preparation: "Chuẩn bị",
  paper_parse: "Paper: phân tích câu",
  paper_query: "Paper: truy vấn graph",
  paper_pending: "Paper: chờ kết quả",
  paper_wait: "Paper: tổng chờ",
  total: "Tổng",
};
const paperModes: Record<string, string> = {
  compiled: "Đã dựng đầy đủ điều kiện graph",
  partial: "Dựng được một phần điều kiện graph",
  relaxed: "Nới điều kiện graph mới tìm được nơi phù hợp",
  empty: "Điều kiện graph không khớp nơi nào",
  no_relation: "Câu chỉ nêu tên, không có quan hệ để lọc graph",
  unresolved: "Không nhận ra thực thể hoặc quan hệ trong câu",
  timeout: "Quá thời gian chờ, giữ thứ hạng tìm theo cả câu",
  error: "Lỗi khi phân tích, giữ thứ hạng tìm theo cả câu",
};
function plannerSource(planner: RunResult["planner"]) {
  if (planner.route === "heuristic") return "Luật cục bộ (heuristic)";
  if (planner.route === "paper_fallback")
    return "Paper fallback (Stanza + graph)";
  return "Không có kế hoạch";
}
function paperSummary(paper: PaperFallback | undefined) {
  if (!paper) return "";
  const mode = paperModes[paper.mode] ?? paper.mode;
  const places = paper.locations?.length
    ? ` Địa danh: ${paper.locations.join(", ")}.`
    : "";
  return ` ${mode}.${places}`;
}
function Code({ value }: { value: unknown }) {
  return (
    <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-sidebar p-4 text-xs break-words whitespace-pre-wrap text-sidebar-foreground">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
function StepCard({ step, index }: { step: Step; index: number }) {
  const facts: [string, string | number][] = [
    ["Thực thể", step.entity_mention ?? "Chưa nêu tên cụ thể"],
    [
      "Phụ thuộc",
      step.depends_on.length ? step.depends_on.join(", ") : "Không có",
    ],
  ];
  if (step.action === "retrieve_images")
    facts.push(["Số ảnh", step.count ?? "Không yêu cầu cụ thể"]);
  return (
    <article className="rounded-lg border border-input/70 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="grid size-7 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">
          {index + 1}
        </span>
        <h3 className="font-semibold">
          {step.action === "resolve_entity" ? "Xác định thực thể" : "Tìm ảnh"}
        </h3>
        <span className="ml-auto text-xs text-muted-foreground">
          {step.id}, {step.target_id}
        </span>
      </div>
      <p className="mt-3 text-sm">{step.search_text}</p>
      <dl className="mt-3 space-y-1.5 border-t border-input/70 pt-3 text-sm">
        {facts.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="text-right">{value}</dd>
          </div>
        ))}
      </dl>
      {step.conditions.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {step.conditions.map((c, i) => (
            <span key={i} className="rounded-md bg-muted px-2 py-1 text-xs">
              {c}
            </span>
          ))}
        </div>
      )}
      {step.graph && (
        <details className="group mt-3 text-sm">
          <summary className="flex cursor-pointer items-center gap-1 text-primary">
            Điều kiện graph{" "}
            <ChevronDown
              size={14}
              className="transition-transform group-open:rotate-180"
            />
          </summary>
          <Code value={step.graph} />
        </details>
      )}
    </article>
  );
}

export function Playground() {
  return (
    <RequireAdmin returnTo="/playground">
      <PlaygroundForm />
    </RequireAdmin>
  );
}

function PlaygroundForm() {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<"planner" | "search">("planner");
  const [method, setMethod] = useState("hybrid");
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<RunResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!text.trim() || pending) return;
    setPending(true);
    setError(null);
    setResult(null);
    try {
      const response = await apiRequest<RunResult>("/v1/playground/run", {
        method: "POST",
        json: { text: text.trim(), mode, method },
      });
      setResult(response);
    } catch (err) {
      if (
        err instanceof ApiError &&
        typeof err.body === "object" &&
        err.body !== null &&
        "detail" in err.body &&
        typeof err.body.detail === "string"
      )
        setError(err.body.detail);
      else
        setError(
          "Không kết nối được backend. Kiểm tra backend đang chạy rồi thử lại.",
        );
    } finally {
      setPending(false);
    }
  }
  const plan = result?.planner.plan;
  const groups = result?.execution?.groups ?? [];
  const imageCount = groups.reduce(
    (sum, group) => sum + group.results.length,
    0,
  );

  return (
    <Page className="max-w-7xl">
      <PageHeader
        title="Playground"
        description="Nhập yêu cầu để xem planner hiểu câu hỏi và pipeline tìm ảnh như thế nào."
      />
      <Card aria-label="Truy vấn thử nghiệm">
        <form onSubmit={submit} className="space-y-4 p-5">
          <div className="space-y-1.5">
            <label htmlFor="query" className="block text-sm font-medium">
              Bạn muốn tìm ảnh gì?
            </label>
            <textarea
              id="query"
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={4000}
              required
              disabled={pending}
              placeholder="Ví dụ: Tìm ảnh bên trong khu chợ có mặt tiền vàng nhạt ở Đà Nẵng…"
              rows={3}
              className={cn(fieldClass, "h-auto resize-y py-2.5")}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted-foreground">Thử nhanh</span>
            {examples.map((example) => (
              <Button
                key={example.label}
                type="button"
                variant="outline"
                size="sm"
                disabled={pending}
                onClick={() => setText(example.text)}
              >
                {example.label}
              </Button>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-input/70 pt-4">
            <fieldset
              className="inline-flex rounded-lg bg-muted p-1"
              disabled={pending}
            >
              <legend className="sr-only">Chế độ chạy</legend>
              {(
                [
                  ["planner", "Chỉ planner", Workflow],
                  ["search", "Planner + tìm ảnh", Images],
                ] as const
              ).map(([value, label, Icon]) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={mode === value}
                  onClick={() => setMode(value)}
                  className="flex h-8 cursor-pointer items-center gap-2 rounded-md px-3 text-sm text-muted-foreground aria-pressed:bg-surface aria-pressed:font-medium aria-pressed:text-foreground aria-pressed:shadow-xs"
                >
                  <Icon size={15} />
                  {label}
                </button>
              ))}
            </fieldset>
            <div className="flex flex-wrap items-center gap-3">
              {mode === "search" && (
                <Select
                  aria-label="Phương pháp tìm kiếm"
                  className="w-48"
                  value={method}
                  onChange={(e) => setMethod(e.target.value)}
                  disabled={pending}
                >
                  <option value="hybrid">Hybrid (RRF 1:1)</option>
                  <option value="vector">Vector</option>
                  <option value="keyword">Keyword (BM25)</option>
                </Select>
              )}
              <Button disabled={pending || !text.trim()} type="submit">
                {pending ? (
                  <LoaderCircle className="animate-spin" />
                ) : (
                  <Search />
                )}
                {pending ? "Đang xử lý…" : "Chạy thử"}
              </Button>
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            Luật cục bộ lập kế hoạch khi nhận ra tên nơi trong catalog. Câu
            không lập được kế hoạch sẽ tìm theo nguyên câu rồi xếp lại theo
            graph và địa danh (paper fallback). Không gọi LLM; ảnh được tìm
            trong dataset hiện có.
          </p>
        </form>
      </Card>
      {error && (
        <Alert role="alert" tone="danger">
          {error}
        </Alert>
      )}
      <div aria-live="polite" aria-busy={pending} className="space-y-6">
        {pending && (
          <Card className="flex items-center gap-4 p-5">
            <LoaderCircle className="size-6 shrink-0 animate-spin text-primary" />
            <div>
              <p className="font-semibold">
                Đang lập kế hoạch và xử lý yêu cầu
              </p>
              <p className="text-sm text-muted-foreground">
                Lần chạy đầu tiên sau khi khởi động có thể cần nạp model
                embedding và Stanza.
              </p>
            </div>
          </Card>
        )}
        {result && (
          <>
            <Card>
              <CardHeader
                title={`“${result.text}”`}
                description={`${plannerSource(result.planner)}, chế độ ${
                  result.mode === "planner"
                    ? "chỉ planner"
                    : `tìm ảnh (${result.method})`
                }`}
              />
              <dl className="grid grid-cols-2 gap-4 p-5 lg:grid-cols-4">
                {[
                  [
                    "Planner phân loại",
                    plan?.query_type ?? "Không có kế hoạch",
                  ],
                  ["Tổng thời gian", seconds(result.timing_ms.total ?? 0)],
                  [
                    "Ảnh khớp",
                    result.mode === "search"
                      ? groups.reduce(
                          (sum, group) =>
                            sum +
                            group.results.filter((r) => r.match === "strong")
                              .length,
                          0,
                        )
                      : "Chưa tìm ảnh",
                  ],
                  [
                    "Ảnh trả về",
                    result.mode === "search" ? imageCount : "Chưa tìm ảnh",
                  ],
                ].map(([label, value]) => (
                  <div key={label}>
                    <dt className="text-sm text-muted-foreground">{label}</dt>
                    <dd className="mt-1 text-lg font-semibold break-words tabular-nums">
                      {value}
                    </dd>
                  </div>
                ))}
              </dl>
            </Card>
            {result.planner.route === "paper_fallback" && (
              <Alert tone="info">
                Luật cục bộ không lập được kế hoạch. Kết quả tìm theo nguyên
                câu, ưu tiên ảnh thuộc nơi graph và địa danh tìm được.
                {paperSummary(result.execution?.paper_fallback)}
              </Alert>
            )}
            {result.planner.status !== "ok" && (
              <Alert role="alert" tone="danger">
                Planner chưa tạo được kế hoạch (
                {result.planner.error_code ?? "không rõ lỗi"}).
              </Alert>
            )}
            {plan?.needs_clarification && (
              <Alert tone="warning">
                <strong>Planner cần bạn làm rõ: </strong>
                {plan.clarification_question}
              </Alert>
            )}
            {(plan ? !plan.needs_clarification : !!result.execution) && (
              <div
                className={cn(
                  "grid items-start gap-6",
                  plan && "xl:grid-cols-[380px_1fr]",
                )}
              >
                {plan && (
                  <Card>
                    <CardHeader
                      title="Kế hoạch"
                      description={`${plan.steps.length} bước`}
                    />
                    <div className="p-4">
                      {plan.steps.map((step, index) => (
                        <div key={step.id}>
                          {index > 0 && (
                            <ArrowDown
                              aria-hidden
                              className="mx-auto my-1.5 size-4 text-muted-foreground"
                            />
                          )}
                          <StepCard step={step} index={index} />
                        </div>
                      ))}
                      <p className="mt-3 text-xs text-muted-foreground">
                        Loại câu hỏi và các bước ở trên do luật cục bộ suy ra,
                        có thể chưa chính xác.
                      </p>
                    </div>
                  </Card>
                )}
                <Card className="min-w-0">
                  <CardHeader
                    title="Kết quả ảnh"
                    description={
                      result.execution ? `${imageCount} ảnh` : undefined
                    }
                    actions={
                      result.execution && (
                        <Badge tone="info">
                          {statusLabel(result.execution.status)}
                        </Badge>
                      )
                    }
                  />
                  {!result.execution && (
                    <EmptyState
                      icon={Images}
                      title="Đang xem riêng planner"
                      description="Chọn “Planner + tìm ảnh” rồi chạy lại để xem kết quả theo kế hoạch."
                    />
                  )}
                  {result.execution && (
                    <div className="space-y-8 p-5">
                      {result.execution.message && (
                        <Alert role="alert" tone="danger">
                          {result.execution.message}
                        </Alert>
                      )}
                      {groups.map((group) => (
                        <article key={group.target_id} className="space-y-3">
                          <div>
                            <h3 className="font-semibold">
                              {group.search_text}
                            </h3>
                            <p className="text-sm text-muted-foreground">
                              {group.target_id}: {statusLabel(group.status)}
                              {group.verification_status ===
                                "visual_bridge_unverified" &&
                                ". Nơi chứa được suy đoán từ ảnh tương tự, chưa xác minh"}
                            </p>
                          </div>
                          {!group.results.length && (
                            <Alert tone="warning">
                              {group.status === "unsupported_graph_relation"
                                ? "Bước nhận diện qua cảnh khác hoặc quan hệ này chưa được pipeline hỗ trợ. Có kế hoạch không đồng nghĩa đã tìm được ảnh."
                                : "Chưa có ảnh trả về cho mục tiêu này. Xem kế hoạch và chi tiết thực thi bên dưới."}
                            </Alert>
                          )}
                          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                            {group.results.map((row) => (
                              <figure
                                key={row.image_id}
                                className="overflow-hidden rounded-lg border border-input/70"
                              >
                                <a
                                  href={row.image_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  aria-label={`Mở ảnh ${row.entity_names.join(", ")}`}
                                >
                                  <Image
                                    src={row.image_url}
                                    alt={
                                      row.caption || row.entity_names.join(", ")
                                    }
                                    width={480}
                                    height={340}
                                    unoptimized
                                    className="aspect-[4/3] w-full bg-muted object-cover"
                                  />
                                </a>
                                <figcaption className="space-y-1 p-3">
                                  <strong className="block text-sm font-medium">
                                    {row.entity_names.join(", ") ||
                                      "Ảnh trong dataset"}
                                  </strong>
                                  <p className="line-clamp-3 text-xs text-muted-foreground">
                                    {row.caption}
                                  </p>
                                  <span className="flex items-center justify-between gap-2 text-xs text-muted-foreground tabular-nums">
                                    Điểm xếp hạng: {row.score.toFixed(4)}
                                    {row.match === "strong" && (
                                      <Badge tone="success">Khớp</Badge>
                                    )}
                                  </span>
                                </figcaption>
                              </figure>
                            ))}
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </Card>
              </div>
            )}
            <Card>
              <details className="group">
                <summary className="flex cursor-pointer items-center justify-between px-5 py-4 text-sm font-medium">
                  Thời gian & chi tiết thực thi
                  <ChevronDown
                    size={16}
                    className="transition-transform group-open:rotate-180"
                  />
                </summary>
                <div className="space-y-4 border-t border-input/70 p-5">
                  <dl className="grid grid-cols-2 gap-4 sm:grid-cols-5">
                    {Object.entries(result.timing_ms).map(([name, value]) => (
                      <div key={name}>
                        <dt className="text-xs text-muted-foreground">
                          {timingLabels[name] ?? name}
                        </dt>
                        <dd className="font-semibold tabular-nums">
                          {seconds(value)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <p className="text-xs text-muted-foreground">
                    Thời gian tổng có tính cả nạp model ở lần tìm ảnh đầu tiên.
                    Điểm xếp hạng không phải xác suất đúng.
                  </p>
                  <details className="text-sm">
                    <summary className="cursor-pointer text-primary">
                      JSON phản hồi
                    </summary>
                    <Code value={result} />
                  </details>
                </div>
              </details>
            </Card>
          </>
        )}
        {!pending && !result && !error && (
          <Card>
            <EmptyState
              icon={Workflow}
              title="Từ câu hỏi đến kế hoạch tìm ảnh"
              description="Xem planner tách mục tiêu, xác định thực thể và nối các bước phụ thuộc trước khi tìm kiếm."
            />
          </Card>
        )}
      </div>
    </Page>
  );
}
