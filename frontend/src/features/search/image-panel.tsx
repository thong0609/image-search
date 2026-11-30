"use client";

import { useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { mediaRequest } from "@/lib/api/client";
import { authMessage } from "@/features/auth/auth-provider";
import type { SearchItem } from "./types";

type Props = {
  item: SearchItem;
  onClose: () => void;
  onMove: (step: 1 | -1) => void;
};

export function ImagePanel({ item, onClose, onMove }: Props) {
  const close = useRef<HTMLButtonElement>(null);
  const [preview, setPreview] = useState<{ id: string; url: string } | null>(
    null,
  );
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState(false);
  useEffect(() => {
    let cancelled = false;
    let url = "";
    mediaRequest(`/v1/images/${item.id}/preview`)
      .then((blob) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setPreview({ id: item.id, url });
      })
      .catch((error) => {
        if (!cancelled) setError(authMessage(error));
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [item.id]);
  async function download() {
    setDownloading(true);
    setError("");
    try {
      const blob = await mediaRequest(`/v1/images/${item.id}/download`, "POST");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${item.id}.${blob.type.split("/")[1] || "jpg"}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setError(authMessage(error));
    } finally {
      setDownloading(false);
    }
  }

  // Chỉ đưa focus vào panel khi mở, không giật lại khi chuyển ảnh.
  useEffect(() => close.current?.focus({ preventScroll: true }), []);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.target instanceof HTMLInputElement) return;
      if (event.key === "Escape") onClose();
      else if (event.key === "ArrowLeft") onMove(-1);
      else if (event.key === "ArrowRight") onMove(1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, onMove]);

  return (
    <aside
      aria-label="Chi tiết ảnh"
      className="fixed inset-0 z-40 overflow-y-auto bg-surface lg:sticky lg:inset-auto lg:top-[88px] lg:z-0 lg:h-[calc(100dvh-104px)] lg:w-[40%] lg:shrink-0 lg:rounded-xl lg:border lg:border-t-[3px] lg:border-input lg:border-t-gold lg:shadow-xs"
    >
      <div className="sticky top-0 z-10 flex items-center justify-between bg-surface/95 px-3 py-2">
        <span className="truncate pl-2 text-sm text-muted-foreground">
          {item.source_name ?? "Kho ảnh"}
        </span>
        <span className="flex shrink-0">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Ảnh trước"
            onClick={() => onMove(-1)}
          >
            <ChevronLeft />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Ảnh sau"
            onClick={() => onMove(1)}
          >
            <ChevronRight />
          </Button>
          <Button
            ref={close}
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Đóng"
            onClick={onClose}
          >
            <X />
          </Button>
        </span>
      </div>
      <div className="grid min-h-60 place-items-center bg-foreground">
        {/* eslint-disable-next-line @next/next/no-img-element -- ảnh gốc do backend phục vụ */}
        <img
          key={item.id}
          src={
            preview?.id === item.id
              ? preview.url
              : `/v1/images/${item.id}/thumbnail`
          }
          alt={item.caption || item.title}
          style={{
            backgroundImage: `url(/v1/images/${item.id}/thumbnail)`,
          }}
          className="max-h-[60dvh] w-full bg-contain bg-center bg-no-repeat object-contain"
        />
      </div>
      <div className="space-y-4 p-5">
        {error && (
          <p role="alert" className="text-danger">
            {error}
          </p>
        )}
        <h2 className="font-display text-2xl leading-snug font-semibold">
          {item.title}
        </h2>
        {item.caption && <p className="leading-relaxed">{item.caption}</p>}
        {item.width && item.height && (
          <p className="text-sm text-muted-foreground">
            {item.width} × {item.height}
          </p>
        )}
        {item.source_url && /^https?:\/\//i.test(item.source_url) && (
          <a
            href={item.source_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-sm text-primary underline"
          >
            Xem trang nguồn <ExternalLink size={14} />
          </a>
        )}
        <div>
          <Button className="w-full" onClick={download} disabled={downloading}>
            <Download />
            {downloading ? "Đang tải…" : "Tải ảnh"}
          </Button>
        </div>
      </div>
    </aside>
  );
}
