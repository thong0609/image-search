"use client";

import { useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { LogOut } from "lucide-react";
import { Brand } from "@/components/brand";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/field";
import { Alert, Loading, Page, PageHeader } from "@/components/ui/page";
import { apiRequest } from "@/lib/api/client";
import { useAuth, authMessage } from "./auth-provider";
import { SignInRequired } from "./require-admin";

export function LoginScreen() {
  const { login } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const data = new FormData(event.currentTarget);
    try {
      await login(String(data.get("email")), String(data.get("password")));
      const target = params.get("returnTo") ?? "/";
      const parsed = new URL(target, window.location.origin);
      router.replace(
        parsed.origin === window.location.origin &&
          target.startsWith("/") &&
          !target.startsWith("//")
          ? parsed.pathname + parsed.search
          : "/",
      );
    } catch (error) {
      setError(authMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-8 px-4 py-10">
      <Brand />
      <Card className="w-full max-w-sm space-y-6 border-t-[3px] border-t-gold p-6 sm:p-8">
        <div>
          <h1 className="text-2xl font-semibold">Đăng nhập</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Đăng nhập để xem chi tiết và tải ảnh trong kho.
          </p>
        </div>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email">
            <Input
              name="email"
              type="email"
              autoComplete="username"
              required
              maxLength={254}
            />
          </Field>
          <Field label="Mật khẩu">
            <Input
              name="password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={1024}
            />
          </Field>
          {error && (
            <Alert role="alert" tone="danger">
              {error}
            </Alert>
          )}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? "Đang đăng nhập…" : "Đăng nhập"}
          </Button>
        </form>
        <p className="text-xs text-muted-foreground">
          Liên hệ quản trị viên để được cấp tài khoản hoặc hỗ trợ mật khẩu.
        </p>
      </Card>
      <Link href="/" className="text-sm text-primary underline">
        Tiếp tục tìm ảnh với tư cách khách
      </Link>
    </main>
  );
}

export function AccountScreen() {
  const { user, ready, logout } = useAuth();
  const router = useRouter();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  if (!ready) return <Loading>Đang kiểm tra tài khoản…</Loading>;
  if (!user)
    return (
      <SignInRequired returnTo="/account" title="Đăng nhập để xem tài khoản" />
    );
  async function change(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    const form = new FormData(event.currentTarget);
    if (form.get("new_password") !== form.get("confirm")) {
      setMessage("Mật khẩu nhập lại không khớp.");
      setBusy(false);
      return;
    }
    try {
      await apiRequest("/v1/auth/change-password", {
        method: "POST",
        json: {
          current_password: form.get("current_password"),
          new_password: form.get("new_password"),
        },
      });
      await logout();
      router.replace("/login");
    } catch (error) {
      setMessage(authMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page className="max-w-2xl">
      <PageHeader title="Tài khoản" />
      <Card className="flex flex-wrap items-center gap-4 p-5">
        <span
          aria-hidden
          className="grid size-14 place-items-center rounded-full bg-primary text-xl font-semibold text-primary-foreground"
        >
          {user.display_name.trim().charAt(0).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <p className="font-semibold">{user.display_name}</p>
          <p className="truncate text-sm text-muted-foreground">{user.email}</p>
        </div>
        <Badge tone={user.role === "admin" ? "accent" : "neutral"}>
          {user.role === "admin" ? "Quản trị viên" : "Người dùng"}
        </Badge>
        <Button
          variant="outline"
          onClick={async () => {
            try {
              await logout();
              router.replace("/");
            } catch (error) {
              setMessage(authMessage(error));
            }
          }}
        >
          <LogOut />
          Đăng xuất
        </Button>
      </Card>
      {message && (
        <Alert role="alert" tone="danger">
          {message}
        </Alert>
      )}
      <Card>
        <CardHeader
          title="Đổi mật khẩu"
          description="Đổi mật khẩu sẽ đăng xuất trên mọi thiết bị."
        />
        <form className="max-w-sm space-y-4 p-5" onSubmit={change}>
          {[
            ["current_password", "Mật khẩu hiện tại"],
            ["new_password", "Mật khẩu mới (ít nhất 12 ký tự)"],
            ["confirm", "Nhập lại mật khẩu mới"],
          ].map(([name, label]) => (
            <Field key={name} label={label}>
              <Input
                name={name}
                type="password"
                autoComplete={
                  name === "current_password"
                    ? "current-password"
                    : "new-password"
                }
                required
                minLength={name === "current_password" ? 1 : 12}
                maxLength={1024}
              />
            </Field>
          ))}
          <Button disabled={busy}>Đổi mật khẩu</Button>
        </form>
      </Card>
    </Page>
  );
}
