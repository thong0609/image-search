"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { Lock, ShieldAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState, Loading, Page } from "@/components/ui/page";
import { useAuth } from "./auth-provider";

export function SignInRequired({
  returnTo,
  title,
}: {
  returnTo: string;
  title: string;
}) {
  return (
    <Page>
      <EmptyState icon={Lock} title={title}>
        <Button asChild>
          <Link href={`/login?returnTo=${returnTo}`}>Đăng nhập</Link>
        </Button>
      </EmptyState>
    </Page>
  );
}

/** Chỉ hiển thị nội dung cho quản trị viên đã đăng nhập. */
export function RequireAdmin({
  returnTo,
  children,
}: {
  returnTo: string;
  children: ReactNode;
}) {
  const { user, ready } = useAuth();
  if (!ready) return <Loading>Đang kiểm tra tài khoản…</Loading>;
  if (!user)
    return <SignInRequired returnTo={returnTo} title="Đăng nhập để quản trị" />;
  if (user.role !== "admin")
    return (
      <Page>
        <EmptyState
          icon={ShieldAlert}
          title="Bạn không có quyền quản trị"
          description="Trang này dành cho quản trị viên."
        />
      </Page>
    );
  return children;
}
