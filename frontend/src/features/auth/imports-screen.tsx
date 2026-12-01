"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown,
  CircleCheck,
  FileUp,
  Inbox,
  LoaderCircle,
  Pause,
  Play,
  Send,
  Upload,
  X,
} from "lucide-react";
import { Badge, type Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/field";
import {
  Alert,
  EmptyState,
  Loading,
  Page,
  PageHeader,
} from "@/components/ui/page";
import { Pagination } from "@/components/ui/pagination";
import { Table } from "@/components/ui/table";
import { apiRequest } from "@/lib/api/client";
import { authMessage } from "./auth-provider";
import { OfflineFlow, OfflineFlowIntro } from "./offline-flow";
import { RequireAdmin } from "./require-admin";

export type Batch = {
  pipeline?: Record<string, Record<string, number>>;
  current_stage?: string;
  batch_id: string;
  status: string;
  total: number;
  processed: number;
  counts: Record<string, number>;
  unchanged: number;
  prepared: number;
  registry_embedding?: {
    completed: number;
    total: number;
    updated_at?: string;
  } | null;
  normalization_progress?: {
    completed: number;
    requests: number;
    exact_matches?: number;
    embedded?: number;
    semantic_decisions?: number;
  } | null;
  updated_at?: string;
  work_total?: number;
  graph_enabled?: boolean;
  published?: number;
  metrics: Record<string, number>;
  stages: Record<string, number>;
  messages: string[];
  file_count: number;
  created_at: string;
  can_pause: boolean;
  can_resume: boolean;
  can_publish?: boolean;
  can_retry?: boolean;
  can_cancel: boolean;
};
type GraphMode = "rules" | "hybrid";

type Row = {
  id: string;
  import_id: string;
  line: number;
  entity_name: string;
  status: string;
  error: string | null;
  stage: string | null;
};
type Report = Batch & {
  items: Row[];
  item_total: number;
  import_ids: string[];
};
type Preview = {
  total: number;
  counts: Record<string, number>;
  errors: { line: number; message: string }[];
};
const number = (value: number) => value.toLocaleString("vi-VN");
const labels: Record<string, string> = {
  pending: "Chờ xử lý",
  running: "Đang xử lý",
  succeeded: "Hoàn tất",
  ready_to_publish: "Sẵn sàng công bố",
  completed_with_errors: "Hoàn tất, còn bản ghi lỗi",
  failed: "Có lỗi",
  skipped: "Bỏ qua",
  paused: "Tạm dừng",
  pausing: "Đang tạm dừng",
  cancelled: "Đã hủy",
};
const tones: Record<string, Tone> = {
  running: "info",
  ready_to_publish: "info",
  succeeded: "success",
  completed_with_errors: "warning",
  paused: "warning",
  pausing: "warning",
  failed: "danger",
};
function StatusBadge({ status }: { status: string }) {
  return <Badge tone={tones[status]}>{labels[status] || status}</Badge>;
}
const stages: Record<string, string> = {
  images: "Tải và mã hóa ảnh",
  images_graph: "Tải ảnh, embedding và trích xuất graph song song",
  extraction: "Trích xuất thông tin",
  registry_vectors: "Embedding entity và quan hệ",
  normalization: "Chuẩn hóa thông tin",
  graph_staging: "Lưu dữ liệu",
  graph_staged: "Đã lưu graph",
  publishing: "Công bố ảnh",
  ready_to_publish: "Chờ admin công bố",
  publish_queued: "Chờ công bố",
  publish_failed: "Công bố chưa thành công",
  original_recovery: "Loại khỏi công bố: không khôi phục được ảnh gốc",
  completed: "Hoàn tất",
  staged: "Đã mã hóa, chờ hoàn tất",
  unchanged: "Đã có trong kho, không thay đổi",
  validation: "Kiểm tra dữ liệu",
};
const reasons: Record<string, string> = {
  consecutive_api_errors:
    "Đã gặp 10 lỗi API liên tiếp. Kết quả đã lưu; có thể tiếp tục sau.",
  admin_control: "Đã tạm dừng theo yêu cầu.",
  request_budget_reached:
    "Lượt trước dừng vì giới hạn request cũ. Giới hạn đã được bỏ; lượt nhập vẫn tạm dừng.",
  repeated_invalid_output: "Model trả dữ liệu không hợp lệ nhiều lần.",
  batch_retry_limit: "Đã hết số lần thử lại cho một batch.",
};

export function ImportsScreen() {
  return (
    <RequireAdmin returnTo="/admin/imports">
      <Imports />
    </RequireAdmin>
  );
}
function Imports() {
  const cache = useQueryClient();
  const [files, setFiles] = useState<File[]>([]);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [preview, setPreview] = useState<Preview | null>(null);
  const [collection, setCollection] = useState("");
  const [graph, setGraph] = useState(true);
  const [graphMode, setGraphMode] = useState<GraphMode>("rules");
  const [workers, setWorkers] = useState(16);
  const [selected, setSelected] = useState<string | null>(null);
  const [filter, setFilter] = useState("failed");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [audit, setAudit] = useState(false);
  const { data: collections } = useQuery({
    queryKey: ["collections"],
    queryFn: () =>
      apiRequest<{ items: { id: string; name: string }[] }>("/v1/collections"),
  });
  const history = useQuery({
    queryKey: ["import-batches"],
    queryFn: () =>
      apiRequest<{ items: Batch[] }>("/v1/admin/imports/batches/recent"),
    refetchInterval: 3000,
  });
  const active = selected || history.data?.items[0]?.batch_id;
  const details = useQuery({
    queryKey: ["import-batch", active, filter, offset],
    enabled: !!active,
    queryFn: () =>
      apiRequest<Report>(
        `/v1/admin/imports/batches/${active}?status=${filter}&offset=${offset}`,
      ),
    refetchInterval: 3000,
  });
  const report = details.data;
  function choose(id: string) {
    setSelected(id);
    setOffset(0);
    setAudit(false);
  }
  async function refresh() {
    await cache.invalidateQueries({ queryKey: ["import-batches"] });
    await cache.invalidateQueries({ queryKey: ["import-batch"] });
  }
  async function upload(start: boolean) {
    if (!files.length) return;
    setBusy(true);
    setError("");
    const combined: Preview = { total: 0, counts: {}, errors: [] };
    try {
      for (const [index, file] of files.entries()) {
        const form = new FormData();
        form.set("file", file);
        if (start) {
          form.set("group_id", key);
          form.set(
            "collection_id",
            collection || collections?.items[0]?.id || "",
          );
          form.set("graph_enabled", String(graph));
          form.set("graph_workers", String(workers));
          form.set("graph_mode", graphMode);
          await apiRequest("/v1/admin/imports", {
            method: "POST",
            form,
            headers: { "Idempotency-Key": `${key}-${index}` },
          });
          choose(key);
        } else {
          const result = await apiRequest<Preview>(
            "/v1/admin/imports/preview",
            { method: "POST", form },
          );
          combined.total += result.total;
          for (const [status, count] of Object.entries(result.counts))
            combined.counts[status] = (combined.counts[status] || 0) + count;
          combined.errors.push(
            ...result.errors.map((e) => ({
              ...e,
              message: `${file.name}: ${e.message}`,
            })),
          );
        }
      }
      if (start) {
        setUploadOpen(false);
        setFiles([]);
        setPreview(null);
        setKey(crypto.randomUUID());
      } else setPreview(combined);
    } catch (e) {
      setError(authMessage(e));
    } finally {
      setBusy(false);
      await refresh();
    }
  }
  async function control(
    action: "pause" | "resume" | "resume_only" | "publish" | "cancel",
  ) {
    if (!active) return;
    setBusy(true);
    setError("");
    try {
      await apiRequest(`/v1/admin/imports/batches/${active}/control`, {
        method: "POST",
        json: { action },
      });
      await refresh();
    } catch (e) {
      setError(authMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page>
      <PageHeader
        title="Nhập dữ liệu"
        description="Theo dõi toàn bộ lượt nhập theo số bản ghi đã xử lý."
        actions={
          <Button
            variant={uploadOpen ? "outline" : "default"}
            aria-expanded={uploadOpen}
            onClick={() => setUploadOpen(!uploadOpen)}
          >
            {uploadOpen ? <X /> : <Upload />}
            {uploadOpen ? "Đóng" : "Nhập dữ liệu mới"}
          </Button>
        }
      />
      {(error || history.error || details.error) && (
        <Alert role="alert" tone="danger">
          {error || "Không tải được tiến độ. Đang thử kết nối lại…"}
        </Alert>
      )}
      {(uploadOpen || history.data?.items.length === 0) && (
        <Card>
          <CardHeader
            title="Thêm dữ liệu"
            description="Chỉ nhập dòng approve=yes."
          />
          <div className="grid gap-5 p-5 md:grid-cols-[1fr_300px]">
            <label className="flex min-h-48 cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-input bg-muted/30 p-6 text-center transition-colors focus-within:border-ring hover:border-primary/50 hover:bg-primary/5">
              <span className="grid size-12 place-items-center rounded-full bg-primary/8 text-primary">
                {files.length ? (
                  <CircleCheck className="size-6" />
                ) : (
                  <FileUp className="size-6" />
                )}
              </span>
              <span className="font-medium">Chọn một hoặc nhiều file CSV</span>
              <span className="text-sm text-muted-foreground">
                {files.length
                  ? `${files.length} file đã chọn`
                  : "Tối đa 10 MiB và 10.000 dòng mỗi file"}
              </span>
              <input
                type="file"
                multiple
                accept=".csv,text/csv"
                className="sr-only"
                disabled={busy}
                onChange={(e) => {
                  setFiles(Array.from(e.target.files || []));
                  setPreview(null);
                  setKey(crypto.randomUUID());
                }}
              />
            </label>
            <div className="space-y-4">
              <Field label="Kho nhận ảnh">
                <Select
                  value={collection}
                  disabled={busy}
                  onChange={(e) => {
                    setCollection(e.target.value);
                    setKey(crypto.randomUUID());
                  }}
                >
                  {collections?.items.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <label className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-primary"
                  checked={graph}
                  disabled={busy}
                  onChange={(e) => {
                    setGraph(e.target.checked);
                    setKey(crypto.randomUUID());
                  }}
                />
                Trích xuất và dùng graph để tìm kiếm
              </label>
              {graph && (
                <Field label="Chế độ trích xuất">
                  <Select
                    value={graphMode}
                    disabled={busy}
                    onChange={(e) => {
                      setGraphMode(e.target.value as GraphMode);
                      setKey(crypto.randomUUID());
                    }}
                  >
                    <option value="rules">Chỉ theo luật (không gọi LLM)</option>
                    <option value="hybrid">Lai: luật + LLM bổ sung</option>
                  </Select>
                </Field>
              )}
              <p className="text-xs text-muted-foreground">
                {graph && graphMode === "hybrid"
                  ? "Chế độ lai gọi OpenAI API tính phí, cần OPENAI_API_KEY."
                  : "Không gọi API tính phí."}
              </p>
              <details className="text-sm">
                <summary className="cursor-pointer text-muted-foreground">
                  Cấu hình xử lý
                </summary>
                <Field label="Số worker" className="mt-3">
                  <Input
                    type="number"
                    min={1}
                    max={32}
                    value={workers}
                    disabled={busy}
                    onChange={(e) => {
                      setWorkers(Number(e.target.value));
                      setKey(crypto.randomUUID());
                    }}
                  />
                </Field>
              </details>
            </div>
          </div>
          {preview && (
            <div className="mx-5 mb-5 rounded-lg bg-muted/50 p-4 text-sm">
              <p>
                <strong>{number(preview.total)}</strong> bản ghi:{" "}
                {number(preview.counts.pending || 0)} hợp lệ,{" "}
                {number(preview.counts.skipped || 0)} bỏ qua,{" "}
                {number(preview.counts.failed || 0)} lỗi
              </p>
              {preview.errors.slice(0, 5).map((e, i) => (
                <p key={i} className="mt-1 text-danger">
                  Dòng {e.line}: {e.message}
                </p>
              ))}
            </div>
          )}
          <div className="flex justify-end gap-2 border-t border-input/70 px-5 py-3">
            <Button
              variant="outline"
              disabled={busy || !files.length}
              onClick={() => upload(false)}
            >
              Kiểm tra dữ liệu
            </Button>
            <Button
              disabled={
                busy || !preview || !files.length || workers < 1 || workers > 32
              }
              onClick={() => upload(true)}
            >
              {busy && <LoaderCircle className="animate-spin" />}Bắt đầu nhập
            </Button>
          </div>
        </Card>
      )}
      {report ? (
        <>
          <Card aria-live="polite">
            <CardHeader
              title={
                <span className="flex flex-wrap items-center gap-3">
                  Tiến độ lượt nhập
                  <StatusBadge status={report.status} />
                </span>
              }
              description={`${new Date(report.created_at).toLocaleString("vi-VN")}, ${report.file_count} nguồn dữ liệu`}
              actions={
                <>
                  <Button
                    size="sm"
                    disabled={busy || !report.can_publish}
                    onClick={() => control("publish")}
                  >
                    <Send />
                    Công bố (Publish)
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || !report.can_pause}
                    onClick={() => control("pause")}
                  >
                    <Pause />
                    Tạm dừng
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || !report.can_resume}
                    onClick={() => control("resume_only")}
                    title="Chạy tiếp phần dang dở, giữ nguyên các bản ghi lỗi và số lần thử."
                  >
                    <Play />
                    Chỉ tiếp tục
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || !(report.can_retry ?? report.can_resume)}
                    onClick={() => control("resume")}
                  >
                    <Play />
                    Tiếp tục và thử lại lỗi
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={busy || !report.can_cancel}
                    onClick={() => control("cancel")}
                  >
                    Hủy lượt nhập
                  </Button>
                </>
              }
            />
            <div className="space-y-5 p-5">
              {report.messages.map((m) => (
                <Alert key={m} tone="warning">
                  {reasons[m] || m}
                </Alert>
              ))}
              <OfflineFlow report={report} />
            </div>
          </Card>
          <Card className="overflow-hidden">
            <CardHeader
              title="Bản ghi cần kiểm tra"
              actions={
                <Select
                  aria-label="Lọc bản ghi"
                  className="w-44"
                  value={filter}
                  onChange={(e) => {
                    setFilter(e.target.value);
                    setOffset(0);
                  }}
                >
                  {[
                    "failed",
                    "running",
                    "pending",
                    "skipped",
                    "succeeded",
                    "all",
                  ].map((s) => (
                    <option key={s} value={s}>
                      {s === "all" ? "Tất cả" : labels[s]}
                    </option>
                  ))}
                </Select>
              }
            />
            {!report.items.length ? (
              <EmptyState
                icon={Inbox}
                title={
                  filter === "failed"
                    ? "Chưa có bản ghi lỗi."
                    : "Không có bản ghi trong trạng thái này."
                }
              />
            ) : (
              <Table
                label="Bản ghi cần kiểm tra"
                columns={["Dòng", "Thực thể", "Trạng thái", "Chi tiết"]}
              >
                {report.items.map((r) => (
                  <tr key={r.id}>
                    <td>{r.line}</td>
                    <td className="font-medium">{r.entity_name}</td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                    <td className="text-muted-foreground">
                      {r.error || stages[r.stage || ""] || labels[r.status]}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
            {report.item_total > 50 && (
              <Pagination
                summary={`${offset + 1}–${Math.min(offset + 50, report.item_total)} / ${number(report.item_total)}`}
                hasPrevious={!!offset}
                hasNext={offset + 50 < report.item_total}
                onPrevious={() => setOffset(Math.max(0, offset - 50))}
                onNext={() => setOffset(offset + 50)}
              />
            )}
          </Card>
          <Card>
            <button
              type="button"
              aria-expanded={audit}
              onClick={() => setAudit(!audit)}
              className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl px-5 py-4 text-sm font-medium hover:bg-muted/40"
            >
              {audit ? "Ẩn" : "Mở"} nhật ký kỹ thuật
              <ChevronDown
                aria-hidden
                className={`size-4 transition-transform ${audit ? "rotate-180" : ""}`}
              />
            </button>
            {audit && (
              <div className="space-y-3 border-t border-input/70 p-5">
                {(report.metrics.requests || 0) > 0 && (
                  <p className="text-sm">
                    LLM (chế độ lai): {number(report.metrics.requests || 0)}{" "}
                    request, {number(report.metrics.api_errors || 0)} lỗi API
                    (có retry), {number(report.metrics.input_tokens || 0)} token
                    input, {number(report.metrics.output_tokens || 0)} token
                    output
                  </p>
                )}
                <p className="text-sm">
                  Registry: {number(report.registry_embedding?.completed || 0)}{" "}
                  / {number(report.registry_embedding?.total || 0)} mục đã
                  embedding.
                </p>
                <Audit key={active} ids={report.import_ids} />
              </div>
            )}
          </Card>
        </>
      ) : history.isLoading ? (
        <Loading>Đang tải tiến độ…</Loading>
      ) : (
        <>
          <Card>
            <EmptyState
              icon={Inbox}
              title="Chưa có lượt nhập. Chọn dữ liệu để bắt đầu."
            />
          </Card>
          <OfflineFlowIntro />
        </>
      )}
      {!!history.data?.items.length && (
        <Card className="overflow-hidden">
          <CardHeader title="Các lượt nhập" />
          <Table
            label="Các lượt nhập"
            columns={[
              "Thời gian",
              "Tổng bản ghi",
              "Đã embedding",
              "Đã trích xuất",
              "Lỗi",
              "Trạng thái",
              "",
            ]}
          >
            {history.data.items.map((b) => (
              <tr
                key={b.batch_id}
                className={active === b.batch_id ? "bg-info-soft/60" : ""}
              >
                <td className="whitespace-nowrap">
                  {new Date(b.created_at).toLocaleString("vi-VN")}
                </td>
                <td>{number(b.total)}</td>
                <td>{number(b.prepared)}</td>
                <td>{number(b.metrics.extracted_records || 0)}</td>
                <td>{number(b.counts.failed || 0)}</td>
                <td>
                  <StatusBadge status={b.status} />
                </td>
                <td className="text-right">
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-current={active === b.batch_id ? "true" : undefined}
                    onClick={() => choose(b.batch_id)}
                  >
                    Xem
                  </Button>
                </td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
    </Page>
  );
}
function Audit({ ids }: { ids: string[] }) {
  const [id, setId] = useState(ids[0]);
  const [offset, setOffset] = useState(0);
  const [phase, setPhase] = useState("extraction");
  const { data, error } = useQuery({
    queryKey: ["graph-results", id, offset, phase],
    enabled: !!id,
    queryFn: () =>
      apiRequest<{ total_batches: number; items: unknown[] }>(
        `/v1/admin/imports/${id}/graph-results?offset=${offset}&phase=${phase}`,
      ),
    refetchInterval: 5000,
  });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <Select
          aria-label="Nguồn nhật ký"
          className="w-40"
          value={id}
          onChange={(e) => {
            setId(e.target.value);
            setOffset(0);
          }}
        >
          {ids.map((v, i) => (
            <option key={v} value={v}>
              Nguồn {i + 1}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Giai đoạn nhật ký"
          className="w-40"
          value={phase}
          onChange={(e) => {
            setPhase(e.target.value);
            setOffset(0);
          }}
        >
          <option value="extraction">Trích xuất</option>
          <option value="normalization">Chuẩn hóa</option>
        </Select>
      </div>
      {error ? (
        <Alert role="alert" tone="danger">
          Không tải được nhật ký.
        </Alert>
      ) : (
        <pre className="max-h-96 overflow-auto rounded-lg bg-sidebar p-4 text-xs break-words whitespace-pre-wrap text-sidebar-foreground">
          {JSON.stringify(data?.items || [], null, 2)}
        </pre>
      )}
      <div className="flex justify-end gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={!offset}
          onClick={() => setOffset(Math.max(0, offset - 10))}
        >
          Trước
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={offset + 10 >= (data?.total_batches || 0)}
          onClick={() => setOffset(offset + 10)}
        >
          Sau
        </Button>
      </div>
    </div>
  );
}
