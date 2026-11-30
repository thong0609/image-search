"use client";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ImageOff, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Alert,
  EmptyState,
  Loading,
  Page,
  PageHeader,
} from "@/components/ui/page";
import { Pagination } from "@/components/ui/pagination";
import { apiRequest } from "@/lib/api/client";
import { authMessage } from "./auth-provider";
import { RequireAdmin } from "./require-admin";
type Item = {
  id: string;
  title: string;
  lifecycle: string;
  metadata_revision: number;
  current_version: number | null;
};
export function LibraryScreen() {
  return (
    <RequireAdmin returnTo="/admin/images">
      <Library />
    </RequireAdmin>
  );
}
function Library() {
  const [cursor, setCursor] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const cache = useQueryClient();
  const { data, error, isPending } = useQuery({
    queryKey: ["admin-images", cursor],
    queryFn: () =>
      apiRequest<{ items: Item[]; next_cursor: string | null }>(
        `/v1/admin/images?limit=30${cursor ? `&cursor=${cursor}` : ""}`,
      ),
  });
  async function remove(item: Item) {
    if (!window.confirm(`Gỡ ảnh “${item.title}” khỏi kho công khai?`)) return;
    setBusy(true);
    setMessage("");
    try {
      await apiRequest(`/v1/admin/images/${item.id}`, {
        method: "DELETE",
        headers: { "If-Match": `"${item.metadata_revision}"` },
      });
      await cache.invalidateQueries({ queryKey: ["admin-images"] });
      cache.removeQueries({ queryKey: ["search"] });
      setMessage("Đã gỡ ảnh khỏi tìm kiếm, xem và tải ảnh.");
    } catch (error) {
      setMessage(authMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page>
      <PageHeader
        title="Kho ảnh"
        description="Ảnh đã gỡ không còn xuất hiện trong kết quả mới và không thể xem hoặc tải từ website."
      />
      {message && <Alert>{message}</Alert>}
      {error && (
        <Alert role="alert" tone="danger">
          {authMessage(error)}
        </Alert>
      )}
      {isPending ? (
        <Loading>Đang tải kho ảnh…</Loading>
      ) : data && !data.items.length ? (
        <Card>
          <EmptyState icon={ImageOff} title="Kho chưa có ảnh nào." />
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {data?.items.map((item) => (
            <Card
              key={item.id}
              className="flex flex-col overflow-hidden transition-shadow hover:shadow-md"
            >
              <div className="grid aspect-[4/3] place-items-center bg-muted text-muted-foreground">
                {item.lifecycle === "active" ? (
                  // eslint-disable-next-line @next/next/no-img-element -- thumbnail served by API
                  <img
                    src={`/v1/images/${item.id}/thumbnail`}
                    alt={item.title}
                    className="size-full object-cover"
                    loading="lazy"
                  />
                ) : (
                  <ImageOff aria-hidden className="size-8" />
                )}
              </div>
              <div className="flex-1 p-4">
                <h2
                  className="line-clamp-2 text-sm font-medium"
                  title={item.title}
                >
                  {item.title}
                </h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  Phiên bản {item.current_version}
                </p>
              </div>
              <div className="flex items-center justify-between gap-2 border-t border-input/70 py-2 pr-2 pl-4">
                <Badge
                  tone={item.lifecycle === "active" ? "success" : "neutral"}
                >
                  {item.lifecycle === "active" ? "Đang công bố" : "Đã gỡ"}
                </Badge>
                <Button
                  variant="danger"
                  size="sm"
                  disabled={busy || item.lifecycle !== "active"}
                  onClick={() => remove(item)}
                >
                  <Trash2 />
                  Gỡ khỏi kho
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
      <Card className="[&>div]:border-0">
        <Pagination
          previousLabel="Về đầu"
          nextLabel="Trang sau"
          hasPrevious={!!cursor}
          hasNext={!!data?.next_cursor}
          onPrevious={() => setCursor(null)}
          onNext={() => setCursor(data?.next_cursor ?? null)}
        />
      </Card>
    </Page>
  );
}
