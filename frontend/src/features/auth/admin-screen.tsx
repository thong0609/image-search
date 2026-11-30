"use client";

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { UserPlus, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/field";
import { Alert, Loading, Page, PageHeader } from "@/components/ui/page";
import { Pagination } from "@/components/ui/pagination";
import { Table } from "@/components/ui/table";
import { apiRequest } from "@/lib/api/client";
import { authMessage, type Account } from "./auth-provider";
import { RequireAdmin } from "./require-admin";

export function AdminScreen() {
  return (
    <RequireAdmin returnTo="/admin">
      <Users />
    </RequireAdmin>
  );
}

function Users() {
  const cache = useQueryClient();
  const [cursor, setCursor] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const { data, error, isPending } = useQuery({
    queryKey: ["admin-users", cursor],
    queryFn: () =>
      apiRequest<{ items: Account[]; next_cursor: string | null }>(
        `/v1/admin/users?limit=50${cursor ? `&cursor=${cursor}` : ""}`,
      ),
  });
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    try {
      await apiRequest("/v1/admin/users", { method: "POST", json: values });
      form.reset();
      await cache.invalidateQueries({ queryKey: ["admin-users"] });
      setMessage("Đã tạo tài khoản.");
    } catch (error) {
      setMessage(authMessage(error));
    } finally {
      setBusy(false);
    }
  }
  async function update(account: Account, changes: object) {
    setBusy(true);
    setMessage("");
    try {
      await apiRequest(`/v1/admin/users/${account.id}`, {
        method: "PATCH",
        headers: { "If-Match": `"${account.revision}"` },
        json: changes,
      });
      await cache.invalidateQueries({ queryKey: ["admin-users"] });
    } catch (error) {
      setMessage(authMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page>
      <PageHeader
        title="Người dùng"
        description="Cấp tài khoản, đổi vai trò và khóa quyền truy cập."
        actions={
          <Button
            variant={creating ? "outline" : "default"}
            aria-expanded={creating}
            onClick={() => setCreating(!creating)}
          >
            {creating ? <X /> : <UserPlus />}
            {creating ? "Đóng" : "Cấp tài khoản"}
          </Button>
        }
      />
      {creating && (
        <Card>
          <CardHeader title="Tài khoản mới" />
          <form onSubmit={create} className="grid gap-4 p-5 sm:grid-cols-2">
            <Field label="Họ tên">
              <Input name="display_name" required maxLength={100} />
            </Field>
            <Field label="Email">
              <Input name="email" type="email" required maxLength={254} />
            </Field>
            <Field label="Mật khẩu ban đầu" hint="Ít nhất 12 ký tự.">
              <Input
                name="initial_password"
                type="password"
                autoComplete="new-password"
                minLength={12}
                maxLength={1024}
                required
              />
            </Field>
            <Field label="Vai trò">
              <Select name="role">
                <option value="user">Người dùng</option>
                <option value="admin">Quản trị viên</option>
              </Select>
            </Field>
            <div className="sm:col-span-2">
              <Button disabled={busy}>Tạo tài khoản</Button>
            </div>
          </form>
        </Card>
      )}
      {message && <Alert>{message}</Alert>}
      {error && (
        <Alert role="alert" tone="danger">
          {authMessage(error)}
        </Alert>
      )}
      <Card className="overflow-hidden">
        <CardHeader title="Danh sách tài khoản" />
        {isPending ? (
          <Loading>Đang tải…</Loading>
        ) : (
          <Table
            label="Danh sách tài khoản"
            columns={["Người dùng", "Vai trò", "Trạng thái", ""]}
          >
            {data?.items.map((account) => (
              <tr key={account.id}>
                <td>
                  <div className="flex items-center gap-3">
                    <span
                      aria-hidden
                      className="grid size-9 shrink-0 place-items-center rounded-full bg-muted text-sm font-semibold"
                    >
                      {account.display_name.trim().charAt(0).toUpperCase()}
                    </span>
                    <div>
                      <p className="font-medium">{account.display_name}</p>
                      <p className="text-muted-foreground">{account.email}</p>
                    </div>
                  </div>
                </td>
                <td>
                  <Badge tone={account.role === "admin" ? "accent" : "neutral"}>
                    {account.role === "admin" ? "Quản trị viên" : "Người dùng"}
                  </Badge>
                </td>
                <td>
                  <Badge
                    tone={account.status === "active" ? "success" : "danger"}
                  >
                    {account.status === "active" ? "Hoạt động" : "Đã khóa"}
                  </Badge>
                </td>
                <td>
                  <div className="flex justify-end gap-1">
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={busy}
                      onClick={() => {
                        if (
                          window.confirm(
                            `Đổi vai trò của ${account.email}? Tài khoản sẽ phải đăng nhập lại.`,
                          )
                        )
                          void update(account, {
                            role: account.role === "admin" ? "user" : "admin",
                          });
                      }}
                    >
                      Đổi vai trò
                    </Button>
                    <Button
                      variant={
                        account.status === "active" ? "danger" : "outline"
                      }
                      size="sm"
                      disabled={busy}
                      onClick={() => {
                        if (
                          window.confirm(
                            `${account.status === "active" ? "Khóa" : "Mở khóa"} ${account.email}?`,
                          )
                        )
                          void update(account, {
                            status:
                              account.status === "active"
                                ? "disabled"
                                : "active",
                          });
                      }}
                    >
                      {account.status === "active" ? "Khóa" : "Mở khóa"}
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        )}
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
