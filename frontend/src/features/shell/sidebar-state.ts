"use client";

import { useSyncExternalStore } from "react";

const KEY = "sidebar-collapsed";
const listeners = new Set<() => void>();
let value: boolean | null = null;

function read() {
  if (value === null) {
    try {
      value = localStorage.getItem(KEY) === "1";
    } catch {
      value = false;
    }
  }
  return value;
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
function toggle() {
  value = !read();
  try {
    localStorage.setItem(KEY, value ? "1" : "0");
  } catch {}
  listeners.forEach((listener) => listener());
}

/** Trạng thái thu gọn sidebar, nhớ theo từng trình duyệt. */
export function useSidebarCollapsed() {
  return [useSyncExternalStore(subscribe, read, () => false), toggle] as const;
}
