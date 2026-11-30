import type { ReactNode } from "react";

/** Bảng dữ liệu cuộn ngang được; ô (td) lấy style từ đây. */
export function Table({
  label,
  columns,
  children,
}: {
  label: string;
  columns: string[];
  children: ReactNode;
}) {
  return (
    <div className="relative overflow-x-auto">
      <table
        aria-label={label}
        className="w-full text-left text-sm tabular-nums [&_tbody_tr]:border-t [&_tbody_tr]:border-input/70 [&_tbody_tr:hover]:bg-muted/40 [&_td]:px-5 [&_td]:py-3"
      >
        <thead className="bg-muted/50 text-xs text-muted-foreground">
          <tr>
            {columns.map((column, index) => (
              <th
                key={index}
                scope="col"
                className="px-5 py-2.5 font-medium whitespace-nowrap"
              >
                {column || <span className="sr-only">Thao tác</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
