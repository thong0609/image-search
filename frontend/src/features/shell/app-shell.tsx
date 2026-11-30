"use client";

import { useRef, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  FlaskConical,
  Images,
  LogIn,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Upload,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { Brand } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/features/auth/auth-provider";
import { cn } from "@/lib/utils";
import { useSidebarCollapsed } from "./sidebar-state";

type Item = { href: string; label: string; icon: LucideIcon };

const SEARCH: Item[] = [{ href: "/", label: "Tìm ảnh", icon: Search }];
const ADMIN: Item[] = [
  { href: "/admin/imports", label: "Nhập dữ liệu", icon: Upload },
  { href: "/admin/images", label: "Kho ảnh", icon: Images },
  { href: "/admin", label: "Người dùng", icon: Users },
  { href: "/playground", label: "Playground", icon: FlaskConical },
];

const itemClass =
  "relative flex h-10 items-center gap-3 rounded-lg px-3 text-sm text-sidebar-muted transition-colors hover:bg-white/8 hover:text-sidebar-foreground focus-visible:outline-gold aria-[current=page]:bg-white/12 aria-[current=page]:font-medium aria-[current=page]:text-sidebar-foreground aria-[current=page]:before:absolute aria-[current=page]:before:inset-y-2 aria-[current=page]:before:left-0 aria-[current=page]:before:w-[3px] aria-[current=page]:before:rounded-full aria-[current=page]:before:bg-gold";

function NavItem({
  item,
  collapsed,
  onNavigate,
}: {
  item: Item;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const path = usePathname();
  const Icon = item.icon;
  return (
    <li>
      <Link
        href={item.href}
        onClick={onNavigate}
        aria-current={path === item.href ? "page" : undefined}
        title={collapsed ? item.label : undefined}
        className={cn(itemClass, collapsed && "justify-center px-0")}
      >
        <Icon aria-hidden className="size-[18px] shrink-0" />
        <span className={cn("truncate", collapsed && "sr-only")}>
          {item.label}
        </span>
      </Link>
    </li>
  );
}

function Navigation({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const { user, ready } = useAuth();
  const path = usePathname();
  const list = (items: Item[]) => (
    <ul className="space-y-1">
      {items.map((item) => (
        <NavItem
          key={item.href}
          item={item}
          collapsed={collapsed}
          onNavigate={onNavigate}
        />
      ))}
    </ul>
  );
  return (
    <>
      <nav aria-label="Chính" className="flex-1 space-y-6 overflow-y-auto px-3">
        {list(SEARCH)}
        {user?.role === "admin" && (
          <div>
            <p
              className={cn(
                "mb-2 px-3 text-xs text-sidebar-muted",
                collapsed && "sr-only",
              )}
            >
              Quản trị
            </p>
            {list(ADMIN)}
          </div>
        )}
      </nav>
      <div className="border-t border-white/10 p-3">
        {ready && user ? (
          <Link
            href="/account"
            onClick={onNavigate}
            aria-current={path === "/account" ? "page" : undefined}
            title={collapsed ? user.display_name : undefined}
            className={cn(
              itemClass,
              "h-14",
              collapsed && "justify-center px-0",
            )}
          >
            <span
              aria-hidden
              className="grid size-8 shrink-0 place-items-center rounded-full bg-primary text-sm font-semibold text-primary-foreground"
            >
              {user.display_name.trim().charAt(0).toUpperCase()}
            </span>
            <span className={cn("min-w-0", collapsed && "sr-only")}>
              <span className="block truncate text-sidebar-foreground">
                {user.display_name}
              </span>
              <span className="block truncate text-xs font-normal text-sidebar-muted">
                {user.email}
              </span>
            </span>
          </Link>
        ) : ready ? (
          <ul>
            <NavItem
              item={{ href: "/login", label: "Đăng nhập", icon: LogIn }}
              collapsed={collapsed}
              onNavigate={onNavigate}
            />
          </ul>
        ) : (
          <div className="h-10" />
        )}
      </div>
    </>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [collapsed, toggle] = useSidebarCollapsed();
  const drawer = useRef<HTMLDialogElement>(null);
  const closeDrawer = () => drawer.current?.close();
  // Trang đăng nhập đứng riêng, không cần điều hướng.
  if (path === "/login") return children;

  return (
    <div className="lg:flex">
      <aside
        className={cn(
          "sticky top-0 hidden h-dvh shrink-0 flex-col bg-sidebar text-sidebar-foreground transition-[width] duration-200 motion-reduce:transition-none lg:flex",
          collapsed ? "w-[68px]" : "w-60",
        )}
      >
        <div
          className={cn(
            "flex h-[72px] items-center justify-between px-3",
            collapsed && "justify-center",
          )}
        >
          {!collapsed && <Brand className="pl-3" />}
          <button
            type="button"
            onClick={toggle}
            aria-label={collapsed ? "Mở rộng menu" : "Thu gọn menu"}
            aria-expanded={!collapsed}
            className="grid size-9 cursor-pointer place-items-center rounded-lg text-sidebar-muted hover:bg-white/8 hover:text-sidebar-foreground focus-visible:outline-gold"
          >
            {collapsed ? (
              <PanelLeftOpen className="size-[18px]" />
            ) : (
              <PanelLeftClose className="size-[18px]" />
            )}
          </button>
        </div>
        <Navigation collapsed={collapsed} />
      </aside>

      <div className="sticky top-0 z-30 flex h-14 items-center gap-3 bg-sidebar px-3 text-sidebar-foreground lg:hidden">
        <Button
          variant="ghost"
          size="icon"
          aria-label="Mở menu"
          className="text-sidebar-foreground hover:bg-white/8 hover:text-sidebar-foreground"
          onClick={() => drawer.current?.showModal()}
        >
          <Menu />
        </Button>
        <Brand className="text-xl" />
      </div>
      <dialog
        ref={drawer}
        aria-label="Menu"
        onClick={(event) => {
          if (event.target === event.currentTarget) closeDrawer();
        }}
        className="m-0 h-dvh max-h-none w-64 bg-sidebar p-0 text-sidebar-foreground backdrop:bg-black/50"
      >
        <div className="flex h-full flex-col">
          <div className="flex h-[72px] items-center justify-between px-3">
            <Brand className="pl-3" />
            <button
              type="button"
              onClick={closeDrawer}
              aria-label="Đóng menu"
              className="grid size-9 cursor-pointer place-items-center rounded-lg text-sidebar-muted hover:bg-white/8"
            >
              <X className="size-[18px]" />
            </button>
          </div>
          <Navigation collapsed={false} onNavigate={closeDrawer} />
        </div>
      </dialog>

      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
