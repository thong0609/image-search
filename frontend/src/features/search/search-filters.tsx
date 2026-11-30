"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/field";
export function filtersFromParams(params: {
  get: (key: string) => string | null;
}) {
  return {
    ...(params.get("collection")
      ? { collection_ids: [params.get("collection")] }
      : {}),
    ...(params.get("orientation")
      ? { orientation: params.get("orientation") }
      : {}),
    ...(params.get("min_width")
      ? { min_width: Number(params.get("min_width")) }
      : {}),
    ...(params.get("min_height")
      ? { min_height: Number(params.get("min_height")) }
      : {}),
  };
}
export function SearchFilters() {
  const params = useSearchParams();
  const router = useRouter();
  const { data } = useQuery({
    queryKey: ["collections"],
    queryFn: () =>
      apiRequest<{ items: { id: string; name: string }[] }>("/v1/collections"),
    staleTime: 60000,
  });
  return (
    <form
      id="search-filters"
      aria-label="Bộ lọc ảnh"
      className="mx-4 mt-4 grid items-end gap-4 rounded-xl border border-input bg-surface p-4 shadow-xs sm:mx-6 sm:grid-cols-2 xl:grid-cols-[repeat(4,minmax(0,1fr))_auto]"
      onSubmit={(event) => {
        event.preventDefault();
        const values = new FormData(event.currentTarget);
        const next = new URLSearchParams({ q: params.get("q") ?? "" });
        for (const [key, value] of values)
          if (value) next.set(key, String(value));
        router.push(`/?${next}`);
      }}
    >
      <Field label="Kho ảnh">
        <Select
          name="collection"
          // Danh sách kho về sau lần render đầu; key để chọn lại đúng kho.
          key={data ? "ready" : "loading"}
          defaultValue={params.get("collection") ?? ""}
        >
          <option value="">Tất cả</option>
          {data?.items.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Hướng ảnh">
        <Select
          name="orientation"
          defaultValue={params.get("orientation") ?? ""}
        >
          <option value="">Tất cả</option>
          <option value="landscape">Ngang</option>
          <option value="portrait">Dọc</option>
          <option value="square">Vuông</option>
        </Select>
      </Field>
      <Field label="Rộng tối thiểu (px)">
        <Input
          type="number"
          name="min_width"
          min={1}
          defaultValue={params.get("min_width") ?? ""}
        />
      </Field>
      <Field label="Cao tối thiểu (px)">
        <Input
          type="number"
          name="min_height"
          min={1}
          defaultValue={params.get("min_height") ?? ""}
        />
      </Field>
      <div className="flex gap-2 sm:col-span-2 xl:col-span-1">
        <Button>Áp dụng</Button>
        <Button
          type="button"
          variant="ghost"
          onClick={() =>
            router.push(`/?q=${encodeURIComponent(params.get("q") ?? "")}`)
          }
        >
          Xóa bộ lọc
        </Button>
      </div>
    </form>
  );
}
