"use client";

import { useCallback, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useInfiniteQuery } from "@tanstack/react-query";
import {
  ImageOff,
  MessageCircleQuestion,
  SlidersHorizontal,
  TriangleAlert,
} from "lucide-react";
import { Brand } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/page";
import { apiRequest, ApiError, getSearchOwner } from "@/lib/api/client";
import { GridSkeleton, ImageGrid } from "./image-grid";
import { ImagePanel } from "./image-panel";
import { SearchFilters, filtersFromParams } from "./search-filters";
import { useAuth } from "@/features/auth/auth-provider";
import { SearchBox } from "./search-box";
import type { SearchResponse } from "./types";

const EXAMPLES = [
  "Ảnh mặt nước có thuyền ở Bến thuyền Tràng An Ninh Bình",
  "1 ảnh chợ nổi Cái Răng và 1 ảnh đền ở Tuyên Quang",
  "Ảnh nhân viên bán bánh bao trong bến xe ở Hà Nội có mặt tiền bật đèn chữ xanh ban đêm",
];

function errorMessage(error: unknown) {
  if (error instanceof ApiError && error.status === 503)
    return "Tìm kiếm đang tạm gián đoạn. Vui lòng thử lại sau.";
  if (error instanceof ApiError && error.status === 422)
    return "Câu tìm kiếm không hợp lệ hoặc dài quá 500 ký tự.";
  return "Không kết nối được máy chủ. Vui lòng thử lại.";
}

export function SearchScreen() {
  const router = useRouter();
  const params = useSearchParams();
  const query = (params.get("q") ?? "").trim();
  const search = useCallback(
    (text: string) => router.push(`/?q=${encodeURIComponent(text)}`),
    [router],
  );

  if (!query) return <Landing onSearch={search} />;
  // key: câu mới thì bỏ ảnh đang chọn và đồng bộ lại ô tìm kiếm.
  return (
    <Results key={query + params.toString()} query={query} onSearch={search} />
  );
}

function Landing({ onSearch }: { onSearch: (query: string) => void }) {
  return (
    <main className="mx-auto flex min-h-[calc(100dvh-3.5rem)] lg:min-h-dvh w-full max-w-3xl flex-col justify-center gap-8 px-4 pb-24">
      <div className="space-y-4">
        <h1 className="text-foreground">
          <Brand large />
        </h1>
        <p className="max-w-[46ch] text-lg text-muted-foreground">
          Tả bức ảnh bạn cần bằng một câu tiếng Việt: nơi chốn, người, vật, thời
          điểm.
        </p>
      </div>
      <SearchBox initial="" onSearch={onSearch} autoFocus large />
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">Thử một câu mẫu</p>
        <div className="flex flex-col items-start gap-2">
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => onSearch(example)}
              className="cursor-pointer border-l-2 border-input py-1 pl-3 text-left text-[15px] transition-colors hover:border-primary hover:text-primary"
            >
              {example}
            </button>
          ))}
        </div>
      </div>
    </main>
  );
}

type ResultsProps = { query: string; onSearch: (query: string) => void };

function Results({ query, onSearch }: ResultsProps) {
  const { user } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const [selected, setSelected] = useState<string | null>(params.get("image"));
  const selectImage = (key: string) => {
    if (!user) {
      const target = `/?${params.toString()}&image=${encodeURIComponent(key)}`;
      router.push(`/login?returnTo=${encodeURIComponent(target)}`);
    } else setSelected(key);
  };
  const filters = filtersFromParams(params);
  const filterCount = Object.keys(filters).length;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [owner] = useState(getSearchOwner);
  const {
    data: pages,
    error,
    isFetching,
    isFetchingNextPage,
    hasNextPage,
    fetchNextPage,
    refetch,
  } = useInfiniteQuery({
    queryKey: ["search", query, filters, owner],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      apiRequest<SearchResponse>("/v1/search", {
        method: "POST",
        json: pageParam
          ? { cursor: pageParam, limit: 10 }
          : { query, filters, limit: 10 },
        headers: { "X-Search-Owner": owner },
        signal,
      }),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 10 * 60 * 1000,
  });
  const data = pages?.pages[0];
  const groups = (data?.groups ?? []).map((group) => ({
    ...group,
    items: pages!.pages.flatMap(
      (page) => page.groups.find((g) => g.id === group.id)?.items ?? [],
    ),
  }));
  const items = groups.flatMap((group) =>
    group.items.map((item) => ({ key: `${group.id}:${item.id}`, item })),
  );
  const current = items.findIndex((entry) => entry.key === selected);

  const close = () => {
    setSelected(null);
    if (current >= 0)
      document.getElementById(`result-${items[current].key}`)?.focus();
  };
  const move = (step: 1 | -1) => {
    const next = items[current + step];
    if (!next) return;
    setSelected(next.key);
    document
      .getElementById(`result-${next.key}`)
      ?.scrollIntoView({ block: "nearest" });
  };

  return (
    <>
      <header className="sticky top-14 z-10 flex h-[72px] items-center gap-3 border-b border-input bg-background/95 px-4 backdrop-blur sm:px-6 lg:top-0">
        <div className="min-w-0 max-w-2xl flex-1">
          <SearchBox initial={query} onSearch={onSearch} />
        </div>
        <Button
          variant="outline"
          className="h-12"
          aria-expanded={filtersOpen}
          aria-controls="search-filters"
          onClick={() => setFiltersOpen((open) => !open)}
        >
          <SlidersHorizontal />
          <span className="sr-only sm:not-sr-only">Bộ lọc</span>
          {filterCount > 0 && (
            <span className="grid size-5 place-items-center rounded-full bg-primary text-xs text-primary-foreground">
              {filterCount}
            </span>
          )}
        </Button>
      </header>
      {filtersOpen && <SearchFilters />}
      <div className="flex items-start gap-5 px-4 py-4 sm:px-6">
        <main className="min-w-0 flex-1" aria-busy={isFetching}>
          <div role="status" className="sr-only">
            {isFetching
              ? "Đang tìm ảnh"
              : data && `Tìm thấy ${items.length} ảnh`}
          </div>
          {isFetching && !isFetchingNextPage ? (
            <>
              <p className="mb-4 text-sm text-muted-foreground">
                Đang phân tích câu hỏi và tìm ảnh, có thể mất hơn 10 giây…
              </p>
              <GridSkeleton />
            </>
          ) : error ? (
            <EmptyState icon={TriangleAlert} title={errorMessage(error)}>
              <Button variant="outline" onClick={() => refetch()}>
                Thử lại
              </Button>
            </EmptyState>
          ) : data?.question ? (
            <EmptyState
              icon={MessageCircleQuestion}
              title={data.question}
              description="Hãy viết lại câu tìm kiếm rõ hơn ở ô phía trên."
            />
          ) : items.length === 0 ? (
            <EmptyState icon={ImageOff} title="Không có ảnh phù hợp." />
          ) : (
            <div className="space-y-10">
              {groups.map((group) => {
                const strong = group.items.filter((i) => i.match === "strong");
                const related = group.items.filter((i) => i.match !== "strong");
                return (
                  <section key={group.id} aria-label={group.label}>
                    {groups.length > 1 && (
                      <h2 className="mb-3 font-display text-xl font-semibold">
                        {group.label}
                      </h2>
                    )}
                    {strong.length > 0 && (
                      <ImageGrid
                        group={group.id}
                        items={strong}
                        selected={selected}
                        onSelect={selectImage}
                      />
                    )}
                    {related.length > 0 && (
                      <>
                        <p
                          className={`mb-3 text-sm text-muted-foreground ${strong.length > 0 ? "mt-8 border-t border-input pt-4" : ""}`}
                        >
                          {strong.length > 0
                            ? "Ảnh gần giống"
                            : group.approximate
                              ? "Chưa xác định được đúng nơi bạn tìm, đây là các ảnh gần nhất."
                              : "Không có ảnh khớp chính xác, đây là các ảnh gần nhất."}
                        </p>
                        <ImageGrid
                          group={group.id}
                          items={related}
                          selected={selected}
                          onSelect={selectImage}
                        />
                      </>
                    )}
                  </section>
                );
              })}
            </div>
          )}
          {items.length > 0 && (
            <div className="py-8 text-center">
              {hasNextPage ? (
                <Button
                  variant="outline"
                  disabled={isFetchingNextPage}
                  onClick={() => fetchNextPage()}
                >
                  {isFetchingNextPage ? "Đang tải…" : "Xem thêm ảnh"}
                </Button>
              ) : (
                <p className="text-sm text-muted-foreground">
                  Đã hết kết quả của lượt tìm này.
                </p>
              )}
            </div>
          )}
        </main>
        {user && current >= 0 && (
          <ImagePanel
            item={items[current].item}
            onClose={close}
            onMove={move}
          />
        )}
      </div>
    </>
  );
}
