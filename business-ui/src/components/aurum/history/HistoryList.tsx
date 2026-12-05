"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { useAppShell } from "@/hooks/useAppShell";
import { useHistory } from "@/hooks/useHistory";
import { useFolders } from "@/hooks/useFolders";
import { folderChoices } from "../folders/tree";
import { HistoryGroup } from "./HistoryGroup";
import { HistoryItem } from "./HistoryItem";
import { useTranslations } from "next-intl";
import { useErrorMessage } from "@/lib/errors";

export function HistoryList() {
  const t = useTranslations("history.list");
  const tFolders = useTranslations("folders");
  const errorMessage = useErrorMessage();
  const folders = useFolders().data ?? [];
  // A folder id, "none", or "" for everything.
  const [chosen, setChosen] = useState("");
  const choices = folderChoices(folders);
  // The chosen folder may have been deleted meanwhile.
  const filter =
    folders.length > 0 && (chosen === "none" || choices.some((c) => c.id === chosen)) ? chosen : "";
  const folder = filter || undefined;
  const {
    historyItems,
    isLoading,
    isError,
    error,
    hasNextPage,
    fetchNextPage,
    isFetchingNextPage,
    openConversation,
    refetch,
  } = useHistory({ folder });

  const { agents, myAgents } = useAppShell();
  const allAgents = useMemo(
    () => [...agents, ...myAgents],
    [agents, myAgents]
  );

  const sentinelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!hasNextPage || isFetchingNextPage) return;

    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const [entry] = entries;
        if (entry?.isIntersecting) {
          fetchNextPage();
        }
      },
      { rootMargin: "200px" }
    );

    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [fetchNextPage, hasNextPage, isFetchingNextPage]);

  const paths = new Map<string, string>();
  let top = "";
  for (const choice of choices) {
    if (choice.depth === 0) top = choice.label;
    paths.set(choice.id!, choice.depth === 0 ? top : `${top} / ${choice.label}`);
  }

  const filtered = (content: ReactNode) => (
    <div className="flex flex-col gap-6">
      {folders.length > 0 && (
        <label className="flex items-center gap-2 self-end text-sm text-aurum-text-3">
          {t("filter")}
          <select
            value={filter}
            onChange={(e) => setChosen(e.target.value)}
            className="rounded-md border border-aurum-border bg-aurum-surface px-2 py-1 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
          >
            <option value="">{t("all")}</option>
            <option value="none">{tFolders("none")}</option>
            {[...paths].map(([id, path]) => (
              <option key={id} value={id}>
                {path}
              </option>
            ))}
          </select>
        </label>
      )}
      {content}
    </div>
  );

  if (isLoading && historyItems.length === 0) {
    return filtered(
      <div
        className="flex items-center justify-center py-12 text-aurum-text-3"
        role="status"
        aria-live="polite"
      >
        <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
        {t("loading")}
      </div>
    );
  }

  if (isError && historyItems.length === 0) {
    return filtered(
      <div
        className="rounded-card border border-aurum-border bg-aurum-surface p-6 text-center shadow-card"
        role="alert"
      >
        <p className="text-aurum-err-fg">{t("loadFailed")}</p>
        {error?.message && (
          <p className="mt-1 text-sm text-aurum-err-fg/80">{errorMessage(error)}</p>
        )}
        <button
          type="button"
          onClick={() => refetch()}
          className="mt-4 rounded-md bg-aurum-accent px-4 py-2 text-sm font-medium text-white hover:bg-aurum-accent/90 focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
        >
          {t("retry")}
        </button>
      </div>
    );
  }

  if (historyItems.length === 0) {
    return filtered(
      <div className="py-12 text-center text-aurum-text-3">
        {t(filter ? "emptyFilter" : "empty")}
      </div>
    );
  }

  return filtered(
    <div className="flex flex-col gap-8">
      {historyItems.map((group) => (
        <HistoryGroup key={group.date} date={group.date}>
          {group.conversations.map((conversation) => (
            <HistoryItem
              key={conversation.id}
              conversation={conversation}
              folder={folder}
              folderName={conversation.folderId ? paths.get(conversation.folderId) : undefined}
              agent={allAgents.find((a) => a.id === conversation.agentId)}
              onClick={() => openConversation(conversation.id)}
            />
          ))}
        </HistoryGroup>
      ))}

      {isFetchingNextPage && (
        <div
          className="flex justify-center py-4 text-aurum-text-3"
          role="status"
          aria-live="polite"
        >
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
        </div>
      )}

      {hasNextPage && (
        <div
          ref={sentinelRef}
          data-testid="history-sentinel"
          className="h-8"
          aria-hidden="true"
        />
      )}
    </div>
  );
}
