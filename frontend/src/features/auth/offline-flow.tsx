"use client";

import {
  Check,
  CirclePause,
  LoaderCircle,
  AlertTriangle,
  Database,
  ArrowUpRight,
} from "lucide-react";
import Link from "next/link";
import { Badge, type Tone } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { Table } from "@/components/ui/table";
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
    description:
      "Luật tiếng Việt (Stanza) đọc mô tả và trả entity cùng các quan hệ; chế độ lai thêm LLM bổ sung.",
  },
  {
    title: "Chuẩn hóa graph",
    description:
      "Tra ID/tên/alias trong kho chung. Chế độ luật chỉ nhận mục khớp chính xác; chế độ lai cho LLM đối chiếu mục chưa khớp.",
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
    <Card>
      <CardHeader
        title="Một lượt nhập đi qua những bước nào?"
        description="Batch ảnh sẵn sàng sẽ chuyển ngay sang trích xuất graph. Ảnh chỉ xuất hiện trong tìm kiếm sau bước Công bố."
      />
      <ol className="grid gap-5 p-5 md:grid-cols-5">
        {steps.map((step, i) => (
          <li key={step.title} className="flex gap-3 md:block">
            <StepMarker>{i + 1}</StepMarker>
            <div>
              <p className="font-medium md:mt-3">{step.title}</p>
              <p className="mt-1 text-sm text-muted-foreground">
                {step.description}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </Card>
  );
}
function StepMarker({
  className = "bg-muted text-foreground",
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={`grid size-8 shrink-0 place-items-center rounded-full text-sm font-semibold ${className}`}
    >
      {children}
    </span>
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
        className={`rounded-lg border p-4 ${published ? "border-success/25 bg-success-soft" : paused || r.status === "failed" ? "border-warning/25 bg-warning-soft" : "border-info/25 bg-info-soft"}`}
      >
        <div className="flex items-center gap-2 font-semibold">
          {published ? (
            <Check className="size-5 text-success" />
          ) : paused ? (
            <CirclePause className="size-5 text-warning" />
          ) : r.status === "failed" ? (
            <AlertTriangle className="size-5 text-warning" />
          ) : (
            <LoaderCircle
              className={`size-5 text-info ${r.status === "running" ? "animate-spin" : ""}`}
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
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          ["Tổng dòng CSV", r.total],
          ["Bản ghi cần xử lý", work],
          ["Đã embedding", r.prepared],
          ["Lỗi bản ghi", r.counts.failed || 0],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg border border-input/70 p-4">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums">
              {n(Number(value))}
            </dd>
          </div>
        ))}
      </dl>
      <ol aria-label="Các bước xử lý offline">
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
          const done = completed[i] && !skipped;
          const tone: Tone = done
            ? "success"
            : doing
              ? "info"
              : label === "Tạm dừng"
                ? "warning"
                : label === "Cần xử lý lỗi"
                  ? "danger"
                  : "neutral";
          return (
            <li
              key={step.title}
              className="relative flex gap-4 pb-6 last:pb-0 before:absolute before:top-9 before:bottom-1 before:left-4 before:w-px before:bg-input last:before:hidden"
            >
              <StepMarker
                className={
                  done
                    ? "bg-success text-white"
                    : doing
                      ? "bg-info text-white"
                      : "bg-muted text-muted-foreground"
                }
              >
                {doing ? (
                  <LoaderCircle className="size-4 animate-spin" />
                ) : done ? (
                  <Check className="size-4" />
                ) : (
                  i + 1
                )}
              </StepMarker>
              <div className="grid min-w-0 flex-1 gap-3 pt-1 md:grid-cols-[1fr_280px]">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="font-semibold">{step.title}</h3>
                    <Badge tone={tone}>{label}</Badge>
                  </div>
                  <p className="mt-1 max-w-[60ch] text-sm text-muted-foreground">
                    {step.description}
                  </p>
                </div>
                <div className="text-sm tabular-nums">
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
                      <p className="mt-2 text-xs text-danger">
                        {n(r.counts.failed || 0)} bản ghi lỗi
                      </p>
                    </>
                  )}
                  {i === 2 &&
                    (skipped ? (
                      "—"
                    ) : (
                      <>
                        <strong>{n(extracted)}</strong> / {n(r.prepared)} ảnh
                        sẵn sàng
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
              </div>
            </li>
          );
        })}
      </ol>
      {r.pipeline && Object.keys(r.pipeline).length > 0 && (
        <section
          aria-label="Tiến độ từng bước"
          className="overflow-hidden rounded-lg border border-input/70"
        >
          <h3 className="px-5 py-3 font-semibold">Tiến độ từng bước</h3>
          <Table
            label="Tiến độ từng bước"
            columns={[
              "Bước",
              "Chờ",
              "Đang xử lý",
              "Thành công",
              "Còn lỗi",
              "Request chờ retry",
              "Lỗi đã gặp",
            ]}
          >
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
                <tr key={key}>
                  <td className="font-medium">{label}</td>
                  {[
                    "pending",
                    "running",
                    "completed",
                    "failed",
                    "retry_waiting",
                  ].map((field) => (
                    <td key={field}>{n(value[field] || 0)}</td>
                  ))}
                  <td>
                    {n(value.failures || 0)} bước / {n(value.api_errors || 0)}{" "}
                    API
                  </td>
                </tr>
              );
            })}
          </Table>
          <div className="space-y-2 border-t border-input/70 px-5 py-3 text-xs text-muted-foreground">
            <p>
              Bốn cột tiến độ đếm bản ghi. Một bản ghi đi qua nhiều bước, không
              cộng các hàng. Lỗi đã gặp giữ lịch sử qua các lần tiếp tục; bản
              ghi đang thử lại vẫn có thể còn lỗi trước đó.
            </p>
            {(r.pipeline.extraction?.request_seconds || 0) +
              (r.pipeline.normalization?.request_seconds || 0) >
              0 && (
              <p>
                Tổng thời gian request LLM (chế độ lai): trích xuất{" "}
                {n(Math.round(r.pipeline.extraction?.request_seconds || 0))} s;
                chuẩn hóa{" "}
                {n(Math.round(r.pipeline.normalization?.request_seconds || 0))}{" "}
                s. Các request chạy song song nên đây không phải thời gian chờ
                của cả lượt nhập.
              </p>
            )}
          </div>
        </section>
      )}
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
      className="mt-2 h-1.5 w-full overflow-hidden rounded-full [&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-info [&::-moz-progress-bar]:bg-info"
    />
  );
}
