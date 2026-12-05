"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { cn } from "@/lib/utils";

const TABS = [
  { key: "mine", href: "/history" },
  { key: "shared", href: "/shared" },
] as const;

/** The history page: one's own conversations and those shared with one, as two tabs. */
export function HistoryPageFrame({ tab, children }: { tab: "mine" | "shared"; children: ReactNode }) {
  const t = useTranslations("history.page");
  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="border-b border-aurum-border-soft bg-aurum-surface px-6 pt-4">
        <h1 className="text-base font-semibold text-aurum-text">{t("title")}</h1>
        <p className="text-sm text-aurum-text-3">{t(tab === "mine" ? "subtitle" : "sharedSubtitle")}</p>
        <nav aria-label={t("tabs")} className="mt-3 flex gap-4">
          {TABS.map((item) => (
            <Link
              key={item.key}
              href={item.href}
              aria-current={item.key === tab ? "page" : undefined}
              className={cn(
                "border-b-2 pb-2 text-sm font-semibold transition focus:outline-none focus:ring-2 focus:ring-aurum-accent/50",
                item.key === tab
                  ? "border-aurum-accent text-aurum-text"
                  : "border-transparent text-aurum-text-3 hover:text-aurum-text"
              )}
            >
              {t(item.key)}
            </Link>
          ))}
        </nav>
      </header>

      <main className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto max-w-3xl">{children}</div>
      </main>
    </div>
  );
}
