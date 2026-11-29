"use client";

import {
  Check,
  ChevronRight,
  CirclePause,
  LoaderCircle,
  AlertTriangle,
  Database,
  ArrowUpRight,
} from "lucide-react";
import Link from "next/link";
import type { Batch } from "./imports-screen";

const n = (value: number) => value.toLocaleString("vi-VN");
const steps = [
  {
    title: "Kiểm tra CSV",
    description: "Lấy dòng approve=yes, kiểm tra và loại bản ghi trùng.",
  },
  {
    title: "Chuẩn bị ảnh",
    description: "Tải ảnh, tạo thumbnail và embedding ảnh vào Qdrant.",
  },
  {
    title: "Trích xuất triples",
    description: "LLM đọc metadata và trả entity cùng các quan hệ.",
  },
  {
    title: "Chuẩn hóa graph",
    description:
      "Tra ID/tên/alias trong kho chung; mục chưa khớp mới tìm ứng viên để LLM đối chiếu.",
  },
  {
    title: "Công bố",
    description:
      "Admin bấm Công bố sau khi xử lý xong để đưa dữ liệu vào kho tìm kiếm.",
  },
];
const stageIndex: Record<string, number> = {
  images: 1,
  images_graph: 2,
  extraction: 2,
  registry_vectors: 3,
  normalization: 3,
  graph_staging: 3,
  graph_staged: 3,
  graph_empty: 3,
  publishing: 4,
  ready_to_publish: 4,
  publish_queued: 4,
  publish_failed: 4,
  completed: 4,
};
const tasks: Record<string, string> = {
  images: "Đang tải và embedding ảnh",
  images_graph: "Ảnh và trích xuất graph đang chạy gối đầu",
  extraction: "Đang trích xuất triples",
  registry_vectors: "Đang embedding tên entity và quan hệ",
  normalization: "Đang chuẩn hóa entity và quan hệ",
  graph_staging: "Đang lưu và kiểm tra graph",
  graph_staged: "Graph đã sẵn sàng, chờ công bố",
  publishing: "Đang công bố dữ liệu",
  ready_to_publish: "Đã xử lý xong — chờ admin bấm Công bố",
  publish_queued: "Đang chờ worker công bố dữ liệu",
  publish_failed: "Công bố chưa thành công — có thể bấm Công bố để thử lại",
  completed: "Đã kết thúc lượt xử lý",
};
export function OfflineFlowIntro() {
  return (
    <section className="rounded-2xl border border-input bg-muted/20 p-5">
      <h2 className="font-semibold">Một lượt nhập đi qua những bước nào?</h2>
      <ol className="mt-4 grid gap-4 md:grid-cols-5">
        {steps.map((step, i) => (
          <li key={step.title}>
            <span className="text-xs font-medium text-muted-foreground">
              BƯỚC {i + 1}
            </span>
            <p className="mt-1 font-medium">{step.title}</p>
            <p className="mt-1 text-sm text-muted-foreground">
              {step.description}
            </p>
          </li>
        ))}
      </ol>
      <p className="mt-4 border-t pt-3 text-sm text-muted-foreground">
        Batch ảnh sẵn sàng sẽ chuyển ngay sang LLM. Ảnh chỉ xuất hiện trong tìm
        kiếm sau bước Công bố.
      </p>
    </section>
  );
}
export function OfflineFlow({ report: r }: { report: Batch }) {
  const work = r.work_total ?? r.total;
  const extracted = r.metrics.extracted_records || 0;
  const published = r.published ?? r.counts.succeeded ?? 0;
  const current = stageIndex[r.current_stage || Object.keys(r.stages)[0]] ?? 0;
  const paused = ["paused", "pausing"].includes(r.status);
  const terminal = [
    "succeeded",
    "completed_with_errors",
    "ready_to_publish",
    "failed",
    "cancelled",
  ].includes(r.status);
  const imagesDone = r.prepared + (r.counts.failed || 0) >= work || current > 2;
  const extractionDone =
    !r.graph_enabled || (imagesDone && extracted >= r.prepared && current >= 2);
  const completed = [
    true,
    imagesDone,
    extractionDone,
    current > 3 || r.current_stage === "completed",
    published > 0,
  ];
  const active = [
    false,
    current <= 2 && !imagesDone && r.status !== "pending",
    current <= 2 &&
      !!r.graph_enabled &&
      !extractionDone &&
      (extracted > 0 || r.metrics.in_flight > 0),
    current === 3 || !!r.pipeline?.normalization?.running,
    current === 4 && !published,
  ];
  const waitingFor =
    current === 4
      ? "công bố phiên bản"
      : current >= 3
        ? "chuẩn hóa và kiểm tra graph"
        : "tải ảnh, embedding và trích xuất";
  const heading =
    published > 0
      ? "Dữ liệu đã được công bố"
      : paused
        ? `Đang tạm dừng ở bước ${steps[current].title.toLowerCase()}`
        : r.status === "failed"
          ? `Lượt nhập dừng ở bước ${steps[current].title.toLowerCase()}`
          : tasks[r.current_stage || ""] || "Đang chờ worker xử lý";
  return (
    <div className="space-y-5">
      <div
        className={`rounded-xl border p-4 ${published ? "border-emerald-200 bg-emerald-50" : paused || r.status === "failed" ? "border-amber-200 bg-amber-50" : "border-primary/20 bg-primary/5"}`}
      >
        <div className="flex items-center gap-2 font-semibold">
          {published ? (
            <Check className="size-5 text-emerald-700" />
          ) : paused ? (
            <CirclePause className="size-5" />
          ) : r.status === "failed" ? (
            <AlertTriangle className="size-5" />
          ) : (
            <LoaderCircle
              className={`size-5 ${r.status === "running" ? "animate-spin" : ""}`}
            />
          )}
          {heading}
        </div>
        <p className="mt-1 text-sm">
          {published
            ? `${n(published)} bản ghi đã vào kho tìm kiếm.${r.counts.failed ? ` ${n(r.counts.failed)} bản ghi lỗi được giữ riêng.` : ""}`
            : `Chưa công bố — dữ liệu mới chưa xuất hiện trong tìm kiếm. Còn bước ${waitingFor} trước khi công bố.`}
        </p>
        {published > 0 && (
          <Link
            href="/"
            className="mt-3 inline-flex items-center gap-1 text-sm font-medium underline"
          >
            Mở tìm kiếm
            <ArrowUpRight className="size-4" />
          </Link>
        )}
      </div>
      {r.pipeline && Object.keys(r.pipeline).length > 0 && (
        <section
          aria-label="Tiến độ từng bước"
          className="overflow-x-auto rounded-xl border p-4"
        >
          <h3 className="mb-3 font-semibold">Tiến độ từng bước</h3>
          <table className="w-full text-left text-sm tabular-nums">
            <thead>
              <tr>
                {[
                  "Bước",
                  "Chờ",
                  "Đang xử lý",
                  "Thành công",
                  "Còn lỗi",
                  "Request chờ retry",
                  "Lỗi đã gặp",
                ].map((label) => (
                  <th key={label} className="p-2">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries({
                download: "Tải ảnh",
                embedding: "Embedding ảnh",
                extraction: "Trích xuất triple",
                normalization: "Chuẩn hóa",
                staging: "Lưu graph chờ công bố",
              }).map(([key, label]) => {
                const value = r.pipeline?.[key];
                if (!value) return null;
                return (
                  <tr key={key} className="border-t">
                    <td className="p-2">{label}</td>
                    {[
                      "pending",
                      "running",
                      "completed",
                      "failed",
                      "retry_waiting",
                    ].map((field) => (
                      <td className="p-2" key={field}>
                        {n(value[field] || 0)}
                      </td>
                    ))}
                    <td className="p-2">
                      {n(value.failures || 0)} bước / {n(value.api_errors || 0)}{" "}
                      API
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-3 text-xs text-muted-foreground">
            Bốn cột tiến độ đếm bản ghi. Một bản ghi đi qua nhiều bước, không
            cộng các hàng. Lỗi đã gặp giữ lịch sử qua các lần tiếp tục; bản ghi
            đang thử lại vẫn có thể còn lỗi trước đó.
          </p>
          <p className="mt-2 text-xs text-muted-foreground">
            Tổng thời gian request LLM: trích xuất{" "}
            {n(Math.round(r.pipeline.extraction?.request_seconds || 0))} s;
            chuẩn hóa{" "}
            {n(Math.round(r.pipeline.normalization?.request_seconds || 0))} s.
            Các request chạy song song nên đây không phải thời gian chờ của cả
            lượt nhập.
          </p>
        </section>
      )}
      <ol
        aria-label="Các bước xử lý offline"
        className="grid gap-3 lg:grid-cols-5"
      >
        {steps.map((step, i) => {
          const skipped = !r.graph_enabled && (i === 2 || i === 3);
          const waitingForImage =
            i === 2 &&
            current <= 2 &&
            !imagesDone &&
            !(r.metrics.in_flight || 0);
          const doing = active[i] && !paused && !terminal && !waitingForImage;
          const label = skipped
            ? "Không bật"
            : completed[i]
              ? "Đã xong"
              : active[i] && paused
                ? "Tạm dừng"
                : active[i] && r.status === "failed"
                  ? "Cần xử lý lỗi"
                  : waitingForImage && active[i] && !paused && !terminal
                    ? "Chờ ảnh đã embedding"
                    : doing
                      ? "Đang chạy"
                      : "Chờ bước trước";
          return (
            <li
              key={step.title}
              className={`relative rounded-xl border p-4 ${doing ? "border-primary/50 bg-primary/5" : "border-input"}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-muted-foreground">
                  BƯỚC {i + 1}
                </span>
                {doing ? (
                  <LoaderCircle className="size-4 animate-spin text-primary" />
                ) : completed[i] && !skipped ? (
                  <Check className="size-4 text-emerald-600" />
                ) : (
                  <ChevronRight className="size-4 text-muted-foreground" />
                )}
              </div>
              <h3 className="mt-2 font-semibold">{step.title}</h3>
              <p
                className={`mt-1 text-xs font-medium ${doing ? "text-primary" : "text-muted-foreground"}`}
              >
                {label}
              </p>
              <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
                {step.description}
              </p>
              <div className="mt-4 border-t pt-3 text-sm tabular-nums">
                {i === 0 && (
                  <>
                    <strong>{n(work)}</strong> / {n(r.total)} dòng được nhận
                    <p className="mt-1 text-xs text-muted-foreground">
                      {n(r.total - work)} dòng bỏ qua
                    </p>
                  </>
                )}
                {i === 1 && (
                  <>
                    <strong>{n(r.prepared)}</strong> / {n(work)} đã embedding
                    <Bar
                      value={r.prepared}
                      total={work}
                      name="Tiến độ embedding ảnh"
                    />
                    <p className="mt-2 text-xs text-red-700">
                      {n(r.counts.failed || 0)} bản ghi lỗi
                    </p>
                  </>
                )}
                {i === 2 &&
                  (skipped ? (
                    "—"
                  ) : (
                    <>
                      <strong>{n(extracted)}</strong> / {n(r.prepared)} ảnh sẵn
                      sàng
                      <Bar
                        value={extracted}
                        total={r.prepared}
                        name="Tiến độ trích xuất graph"
                      />
                      <p className="mt-2 text-xs text-muted-foreground">
                        {n(r.pipeline?.extraction?.running || 0)} bản ghi đang
                        trích xuất
                      </p>
                    </>
                  ))}
                {i === 3 &&
                  (skipped ? (
                    "—"
                  ) : (
                    <>
                      <p>
                        Khớp catalog:{" "}
                        <strong>
                          {n(r.normalization_progress?.exact_matches || 0)}
                        </strong>
                        {" mục"}
                      </p>
                      <p className="mt-2">
                        Mục chưa khớp đã embedding:{" "}
                        {n(r.normalization_progress?.embedded || 0)}
                      </p>
                      <p className="mt-2">
                        Quyết định ngữ nghĩa:{" "}
                        {n(r.normalization_progress?.semantic_decisions || 0)}
                      </p>
                      <p className="mt-2">
                        Đã chuẩn hóa:{" "}
                        <strong>
                          {n(r.normalization_progress?.completed || 0)}
                        </strong>{" "}
                        mục
                      </p>
                    </>
                  ))}
                {i === 4 && (
                  <>
                    <strong>{n(published)}</strong> đã công bố
                    <p className="mt-2 text-xs text-muted-foreground">
                      {published
                        ? "Có thể tìm kiếm"
                        : "Chưa có dữ liệu mới trong tìm kiếm"}
                    </p>
                  </>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      <div className="grid gap-3 rounded-xl bg-muted/30 p-4 text-sm sm:grid-cols-3">
        <span>
          Tổng dòng CSV: <strong>{n(r.total)}</strong>
        </span>
        <span>
          Bản ghi cần xử lý: <strong>{n(work)}</strong>
        </span>
        <span>
          Lỗi bản ghi: <strong>{n(r.counts.failed || 0)}</strong>
        </span>
      </div>
      <p className="flex items-start gap-2 text-xs text-muted-foreground">
        <Database className="size-4 shrink-0" />
        Embedding và trích xuất là các bước nối tiếp trên cùng bản ghi, không
        cộng số lượng hai bước. Lỗi tải ảnh được giữ trong bảng bên dưới; phần
        hợp lệ vẫn có thể công bố.
      </p>
      {r.updated_at && (
        <p className="text-xs text-muted-foreground">
          Cập nhật gần nhất: {new Date(r.updated_at).toLocaleString("vi-VN")}
        </p>
      )}
    </div>
  );
}
function Bar({
  value,
  total,
  name,
}: {
  value: number;
  total: number;
  name: string;
}) {
  return (
    <progress
      aria-label={name}
      max={total || 1}
      value={Math.min(value, total)}
      className="mt-2 h-1.5 w-full overflow-hidden rounded-full [&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-primary [&::-moz-progress-bar]:bg-primary"
    />
  );
}
