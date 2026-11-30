"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Upload, Pause, Play, LoaderCircle } from "lucide-react";
import { apiRequest } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import { useAuth, authMessage } from "./auth-provider";
import { fieldClass } from "./account-screen";
import { OfflineFlow, OfflineFlowIntro } from "./offline-flow";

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
  const { user, ready } = useAuth();
  if (!ready) return <p className="p-8">Đang kiểm tra tài khoản…</p>;
  if (!user)
    return (
      <p className="p-8">
        <Link href="/login?returnTo=/admin/imports">Đăng nhập để nhập ảnh</Link>
      </p>
    );
  if (user.role !== "admin")
    return <p className="p-8">Bạn không có quyền quản trị.</p>;
  return <Imports />;
}
function Imports() {
  const cache = useQueryClient();
  const [files, setFiles] = useState<File[]>([]);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [preview, setPreview] = useState<Preview | null>(null);
  const [collection, setCollection] = useState("");
  const [graph, setGraph] = useState(true);
  const [graphMode, setGraphMode] = useState<GraphMode>("hybrid");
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
    <main className="mx-auto max-w-6xl space-y-8 px-5 py-9">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="mb-2 text-sm text-muted-foreground">
            Quản trị / Dữ liệu
          </p>
          <h1 className="text-3xl font-semibold tracking-tight">
            Nhập dữ liệu
          </h1>
          <p className="mt-2 text-muted-foreground">
            Theo dõi toàn bộ lượt nhập theo số bản ghi đã xử lý.
          </p>
        </div>
        <nav className="flex gap-4 text-sm">
          <Button className="gap-2" onClick={() => setUploadOpen(!uploadOpen)}>
            <Upload className="size-4" />
            Nhập dữ liệu mới
          </Button>
          <Link href="/admin">Tài khoản</Link>
          <Link href="/admin/images">Kho ảnh</Link>
          <Link href="/">Tìm ảnh</Link>
        </nav>
      </header>
      {(error || history.error || details.error) && (
        <p
          role="alert"
          className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-800"
        >
          {error || "Không tải được tiến độ. Đang thử kết nối lại…"}
        </p>
      )}
      {!report && <OfflineFlowIntro />}
      {(uploadOpen || history.data?.items.length === 0) && (
        <section className="rounded-2xl border border-input p-5 sm:p-6">
          <h2 className="mb-4 text-lg font-semibold">Thêm dữ liệu</h2>
          <div className="grid gap-5 md:grid-cols-[1fr_240px]">
            <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-input bg-muted/30 p-6 text-center">
              <Upload className="size-6 text-muted-foreground" />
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
            <div className="space-y-3">
              <label className="block text-sm">
                Kho nhận ảnh
                <select
                  className={fieldClass}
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
                </select>
              </label>
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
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
                <label className="text-sm">
                  Chế độ trích xuất
                  <select
                    className={fieldClass}
                    value={graphMode}
                    disabled={busy}
                    onChange={(e) => {
                      setGraphMode(e.target.value as GraphMode);
                      setKey(crypto.randomUUID());
                    }}
                  >
                    <option value="hybrid">Lai: luật + LLM bổ sung</option>
                    <option value="rules">Chỉ theo luật (không gọi LLM)</option>
                  </select>
                </label>
              )}
              <p className="text-xs text-muted-foreground">
                Chỉ nhập dòng approve=yes.{" "}
                {graph && graphMode === "hybrid"
                  ? "Chế độ lai có gọi API tính phí."
                  : "Không gọi API tính phí."}
              </p>
            </div>
          </div>
          <details className="mt-4 text-sm">
            <summary className="cursor-pointer text-muted-foreground">
              Cấu hình xử lý
            </summary>
            <div className="mt-3 grid gap-4 sm:grid-cols-2">
              <label>
                Số worker
                <input
                  className={fieldClass}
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
              </label>
            </div>
          </details>
          {preview && (
            <div className="mt-4 rounded-xl bg-muted/40 p-4 text-sm">
              <p>
                <strong>{number(preview.total)}</strong> bản ghi ·{" "}
                {number(preview.counts.pending || 0)} hợp lệ ·{" "}
                {number(preview.counts.skipped || 0)} bỏ qua ·{" "}
                {number(preview.counts.failed || 0)} lỗi
              </p>
              {preview.errors.slice(0, 5).map((e, i) => (
                <p key={i} className="mt-1 text-red-700">
                  Dòng {e.line}: {e.message}
                </p>
              ))}
            </div>
          )}
          <div className="mt-4 flex gap-3">
            <Button
              className="gap-2"
              variant="outline"
              disabled={busy || !files.length}
              onClick={() => upload(false)}
            >
              Kiểm tra dữ liệu
            </Button>
            <Button
              className="gap-2"
              disabled={
                busy || !preview || !files.length || workers < 1 || workers > 32
              }
              onClick={() => upload(true)}
            >
              {busy && <LoaderCircle className="size-4 animate-spin" />}Bắt đầu
              nhập
            </Button>
          </div>
        </section>
      )}
      {report ? (
        <section
          className="space-y-5 rounded-2xl border border-input p-5 sm:p-6"
          aria-live="polite"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-xl font-semibold">Tiến độ lượt nhập</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {new Date(report.created_at).toLocaleString("vi-VN")} ·{" "}
                {report.file_count} nguồn dữ liệu
              </p>
            </div>
            <span className="rounded-full bg-muted px-3 py-1.5 text-sm font-medium">
              {labels[report.status] || report.status}
            </span>
          </div>
          <OfflineFlow report={report} />
          {report.messages.map((m) => (
            <p
              key={m}
              role="status"
              className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900"
            >
              {reasons[m] || m}
            </p>
          ))}
          <div className="flex flex-wrap gap-3">
            <Button
              disabled={busy || !report.can_publish}
              onClick={() => control("publish")}
            >
              Công bố (Publish)
            </Button>
            <Button
              className="gap-2"
              variant="outline"
              disabled={busy || !report.can_pause}
              onClick={() => control("pause")}
            >
              <Pause className="size-4" />
              Tạm dừng
            </Button>
            <Button
              className="gap-2"
              disabled={busy || !report.can_resume}
              onClick={() => control("resume_only")}
              title="Chạy tiếp phần dang dở, giữ nguyên các bản ghi lỗi và số lần thử."
            >
              <Play className="size-4" />
              Chỉ tiếp tục
            </Button>
            <Button
              className="gap-2"
              variant="outline"
              disabled={busy || !(report.can_retry ?? report.can_resume)}
              onClick={() => control("resume")}
            >
              <Play className="size-4" />
              Tiếp tục và thử lại lỗi
            </Button>
            <Button
              className="gap-2"
              variant="outline"
              disabled={busy || !report.can_cancel}
              onClick={() => control("cancel")}
            >
              Hủy lượt nhập
            </Button>
          </div>
          <div className="border-t pt-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <h3 className="font-medium">Bản ghi cần kiểm tra</h3>
              <select
                aria-label="Lọc bản ghi"
                className="rounded-lg border border-input bg-background p-2 text-sm"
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
              </select>
            </div>
            {!report.items.length ? (
              <p className="rounded-xl bg-muted/30 p-5 text-sm text-muted-foreground">
                {filter === "failed"
                  ? "Chưa có bản ghi lỗi."
                  : "Không có bản ghi trong trạng thái này."}
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr>
                      {["Dòng", "Thực thể", "Trạng thái", "Chi tiết"].map(
                        (t) => (
                          <th
                            key={t}
                            className="border-b px-3 py-2 font-medium text-muted-foreground"
                          >
                            {t}
                          </th>
                        ),
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {report.items.map((r) => (
                      <tr key={r.id}>
                        <td className="border-b px-3 py-3">{r.line}</td>
                        <td className="border-b px-3 py-3">{r.entity_name}</td>
                        <td className="border-b px-3 py-3">
                          {labels[r.status] || r.status}
                        </td>
                        <td className="border-b px-3 py-3">
                          {r.error || stages[r.stage || ""] || labels[r.status]}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {report.item_total > 50 && (
              <div className="mt-3 flex items-center justify-end gap-3 text-sm">
                <span>
                  {offset + 1}–{Math.min(offset + 50, report.item_total)} /{" "}
                  {number(report.item_total)}
                </span>
                <Button
                  className="gap-2"
                  variant="outline"
                  disabled={!offset}
                  onClick={() => setOffset(Math.max(0, offset - 50))}
                >
                  Trước
                </Button>
                <Button
                  className="gap-2"
                  variant="outline"
                  disabled={offset + 50 >= report.item_total}
                  onClick={() => setOffset(offset + 50)}
                >
                  Sau
                </Button>
              </div>
            )}
          </div>
          <div className="border-t pt-4">
            <button
              onClick={() => setAudit(!audit)}
              className="text-sm text-muted-foreground underline underline-offset-4"
            >
              {audit ? "Ẩn" : "Mở"} nhật ký kỹ thuật
            </button>
            {audit && (
              <div className="mt-3 space-y-3">
                <p className="text-sm">
                  {number(report.metrics.requests || 0)} request ·{" "}
                  {number(report.metrics.api_errors || 0)} lỗi API (có retry) ·{" "}
                  {number(report.metrics.input_tokens || 0)} token input ·{" "}
                  {number(report.metrics.output_tokens || 0)} token output
                </p>
                <p className="text-sm">
                  Registry: {number(report.registry_embedding?.completed || 0)}{" "}
                  / {number(report.registry_embedding?.total || 0)} mục đã
                  embedding.
                </p>
                <Audit key={active} ids={report.import_ids} />
              </div>
            )}
          </div>
        </section>
      ) : (
        <section className="rounded-2xl border border-dashed p-10 text-center text-muted-foreground">
          {history.isLoading
            ? "Đang tải tiến độ…"
            : "Chưa có lượt nhập. Chọn dữ liệu để bắt đầu."}
        </section>
      )}
      {!!history.data?.items.length && (
        <section>
          <h2 className="mb-3 text-lg font-semibold">Các lượt nhập</h2>
          <div className="overflow-x-auto rounded-xl border">
            <table className="w-full text-left text-sm">
              <thead className="bg-muted/40">
                <tr>
                  {[
                    "Thời gian",
                    "Tổng bản ghi",
                    "Đã embedding",
                    "Đã trích xuất",
                    "Lỗi",
                    "Trạng thái",
                    "",
                  ].map((t, i) => (
                    <th key={i} className="px-4 py-3 font-medium">
                      {t}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {history.data.items.map((b) => (
                  <tr
                    key={b.batch_id}
                    className={active === b.batch_id ? "bg-muted/20" : ""}
                  >
                    <td className="border-t px-4 py-3">
                      {new Date(b.created_at).toLocaleString("vi-VN")}
                    </td>
                    <td className="border-t px-4 py-3">{number(b.total)}</td>
                    <td className="border-t px-4 py-3">{number(b.prepared)}</td>
                    <td className="border-t px-4 py-3">
                      {number(b.metrics.extracted_records || 0)}
                    </td>
                    <td className="border-t px-4 py-3">
                      {number(b.counts.failed || 0)}
                    </td>
                    <td className="border-t px-4 py-3">{labels[b.status]}</td>
                    <td className="border-t px-4 py-3">
                      <button
                        onClick={() => choose(b.batch_id)}
                        className="font-medium underline underline-offset-4"
                      >
                        Xem
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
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
        <select
          aria-label="Nguồn nhật ký"
          className="rounded-lg border bg-background p-2 text-sm"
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
        </select>
        <select
          aria-label="Giai đoạn nhật ký"
          className="rounded-lg border bg-background p-2 text-sm"
          value={phase}
          onChange={(e) => {
            setPhase(e.target.value);
            setOffset(0);
          }}
        >
          <option value="extraction">Trích xuất</option>
          <option value="normalization">Chuẩn hóa</option>
        </select>
      </div>
      {error ? (
        <p>Không tải được nhật ký.</p>
      ) : (
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-muted/30 p-4 text-xs">
          {JSON.stringify(data?.items || [], null, 2)}
        </pre>
      )}
      <div className="flex gap-3">
        <Button
          className="gap-2"
          variant="outline"
          disabled={!offset}
          onClick={() => setOffset(Math.max(0, offset - 10))}
        >
          Trước
        </Button>
        <Button
          className="gap-2"
          variant="outline"
          disabled={offset + 10 >= (data?.total_batches || 0)}
          onClick={() => setOffset(offset + 10)}
        >
          Sau
        </Button>
      </div>
    </div>
  );
}
