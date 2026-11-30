import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Be_Vietnam_Pro, Fraunces } from "next/font/google";
import { QueryProvider } from "@/lib/providers/query-provider";
import "./globals.css";
import { ServerPreparation } from "@/features/server/server-preparation";
import { AuthProvider } from "@/features/auth/auth-provider";
import { AppShell } from "@/features/shell/app-shell";
const body = Be_Vietnam_Pro({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600"],
  variable: "--font-body",
});
const heading = Fraunces({
  subsets: ["latin", "vietnamese"],
  axes: ["SOFT", "opsz"],
  variable: "--font-heading",
});

export const metadata: Metadata = {
  title: "Tìm ảnh",
  description: "Tìm ảnh bằng câu tiếng Việt",
};
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="vi" className={`${body.variable} ${heading.variable}`}>
      <body>
        <QueryProvider>
          <ServerPreparation>
            <AuthProvider>
              <AppShell>{children}</AppShell>
            </AuthProvider>
          </ServerPreparation>
        </QueryProvider>
      </body>
    </html>
  );
}
