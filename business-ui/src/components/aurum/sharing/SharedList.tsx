"use client";

import Link from "next/link";
import { Loader2, MessageSquare } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { useSharedConversations } from "@/hooks/useSharing";
import { formatShortDate } from "@/lib/date";
import { useErrorMessage } from "@/lib/errors";

/** Conversations of others that the user may read. */
export function SharedList() {
  const t = useTranslations("sharing.list");
  const tHistory = useTranslations("history");
  const locale = useLocale();
  const errorMessage = useErrorMessage();
  const query = useSharedConversations();
  const items = query.data?.pages.flatMap((page) => page.data) ?? [];

  if (!query.data && !query.error) {
    return (
      <div role="status" className="flex items-center justify-center py-12 text-aurum-text-3">
        <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
        {t("loading")}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {query.error && (
        <p role="alert" className="text-center text-aurum-err-fg">
          {errorMessage(query.error)}
        </p>
      )}
      {query.data && items.length === 0 && <p className="py-12 text-center text-aurum-text-3">{t("empty")}</p>}
      {items.map((conversation) => (
        <Link
          key={conversation.id}
          href={`/shared/${conversation.id}`}
          className="flex items-start justify-between gap-4 rounded-card border border-aurum-border bg-aurum-surface p-4 shadow-card transition hover:border-aurum-accent focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
        >
          <span className="flex min-w-0 items-start gap-3">
            <MessageSquare className="mt-1 h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
            <span className="min-w-0">
              <span className="block truncate text-base font-semibold text-aurum-text">
                {conversation.title || tHistory("newConversation")}
              </span>
              <span className="block text-sm text-aurum-text-3">{t("by", { name: conversation.owner.name })}</span>
            </span>
          </span>
          <span className="shrink-0 text-xs text-aurum-text-3">
            {formatShortDate(conversation.lastMessageAt ?? conversation.createdAt, locale)}
          </span>
        </Link>
      ))}
      {query.hasNextPage && (
        <Button
          type="button"
          variant="secondary"
          className="self-center"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          {t("more")}
        </Button>
      )}
    </div>
  );
}
