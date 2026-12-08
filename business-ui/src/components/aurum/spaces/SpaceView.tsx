"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Loader2, MessageSquare } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { useHistory } from "@/hooks/useHistory";
import { useConversationSpace, useSpace, useSpaceActions, useSpaceConversations } from "@/hooks/useSpaces";
import { formatShortDate } from "@/lib/date";
import { useErrorMessage } from "@/lib/errors";
import type { SpaceConversation } from "@/lib/spaces-api";
import { SpaceMembersEditor } from "./SpaceMembersEditor";

function Row({ conversation, mayTakeOut }: { conversation: SpaceConversation; mayTakeOut: boolean }) {
  const t = useTranslations("spaces.view");
  const tHistory = useTranslations("history");
  const tRole = useTranslations("spaces.role");
  const locale = useLocale();
  const { openConversation } = useHistory();
  const { takeOut } = useConversationSpace(conversation.id);
  const title = conversation.title || tHistory("newConversation");
  const own = conversation.access === "owner";
  const body = (
    <span className="flex min-w-0 items-start gap-3">
      <MessageSquare className="mt-1 h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
      <span className="min-w-0">
        <span className="block truncate text-base font-semibold text-aurum-text">{title}</span>
        <span className="block text-sm text-aurum-text-3">
          {t("by", { name: conversation.owner.name })} ·{" "}
          {tRole(conversation.access === "viewer" ? "viewer" : "participant")}
        </span>
      </span>
    </span>
  );
  const frame =
    "flex min-w-0 flex-1 items-start justify-between gap-4 text-left focus:outline-none focus:ring-2 focus:ring-aurum-accent/50";
  return (
    <div className="flex items-center gap-2 rounded-card border border-aurum-border bg-aurum-surface p-4 shadow-card transition hover:border-aurum-accent">
      {own ? (
        <button type="button" className={frame} onClick={() => openConversation(conversation.id)}>
          {body}
        </button>
      ) : (
        <Link href={`/shared/${conversation.id}`} className={frame}>
          {body}
        </Link>
      )}
      <span className="shrink-0 text-xs text-aurum-text-3">
        {formatShortDate(conversation.lastMessageAt ?? conversation.createdAt, locale)}
      </span>
      {mayTakeOut && (
        <Button
          type="button"
          variant="secondary"
          disabled={takeOut.isPending}
          aria-label={t("takeOutLabel", { title })}
          onClick={() => takeOut.mutate()}
        >
          {t("takeOut")}
        </Button>
      )}
    </div>
  );
}

/** One space: its conversations, its members, and for a manager its name and its end. */
export function SpaceView({ spaceId }: { spaceId: string }) {
  const t = useTranslations("spaces.view");
  const tRole = useTranslations("spaces.role");
  const errorMessage = useErrorMessage();
  const router = useRouter();
  const space = useSpace(spaceId);
  const conversations = useSpaceConversations(spaceId);
  const { rename, remove } = useSpaceActions(spaceId);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);

  if (space.error) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
        <p role="alert" className="text-aurum-text-2">
          {errorMessage(space.error)}
        </p>
        <Link href="/spaces" className="text-sm font-medium text-aurum-accent hover:underline">
          {t("back")}
        </Link>
      </div>
    );
  }
  if (!space.data) {
    return (
      <div role="status" className="flex flex-1 items-center justify-center text-aurum-text-3">
        <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
        {t("loading")}
      </div>
    );
  }

  const current = space.data;
  const manager = current.role === "manager";
  const items = conversations.data?.pages.flatMap((page) => page.data) ?? [];
  const failure = rename.error ?? remove.error ?? conversations.error;

  function save(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    rename.mutate(trimmed, { onSuccess: () => setEditing(false) });
  }

  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="flex items-center gap-3 border-b border-aurum-border-soft bg-aurum-surface px-6 py-4">
        <Link
          href="/spaces"
          aria-label={t("back")}
          className="rounded p-1 text-aurum-text-3 hover:text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
        >
          <ArrowLeft className="h-5 w-5" aria-hidden="true" />
        </Link>
        <div className="min-w-0 flex-1">
          {editing ? (
            <form onSubmit={save} className="flex gap-2">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={100}
                aria-label={t("renameLabel")}
                className="min-w-0 flex-1 rounded-input border border-aurum-border bg-aurum-bg px-3 py-1 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
              />
              <Button type="submit" disabled={rename.isPending || !name.trim()}>
                {t("save")}
              </Button>
              <Button type="button" variant="secondary" onClick={() => setEditing(false)}>
                {t("cancel")}
              </Button>
            </form>
          ) : (
            <h1 className="truncate text-base font-semibold text-aurum-text">{current.name}</h1>
          )}
          <p className="text-sm text-aurum-text-3">{t("you", { role: tRole(current.role) })}</p>
        </div>
        {manager && !editing && (
          <>
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setName(current.name);
                setEditing(true);
              }}
            >
              {t("rename")}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setConfirmOpen(true)}>
              {t("delete")}
            </Button>
          </>
        )}
      </header>

      <main className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto flex max-w-3xl flex-col gap-6">
          {failure && (
            <p role="alert" className="text-aurum-err-fg">
              {errorMessage(failure)}
            </p>
          )}
          <section aria-labelledby="space-conversations" className="flex flex-col gap-3">
            <h2 id="space-conversations" className="text-sm font-semibold text-aurum-text">
              {t("conversations")}
            </h2>
            {conversations.data && items.length === 0 && (
              <p className="text-sm text-aurum-text-3">{t("noConversations")}</p>
            )}
            {items.map((conversation) => (
              <Row
                key={conversation.id}
                conversation={conversation}
                mayTakeOut={manager || conversation.access === "owner"}
              />
            ))}
            {conversations.hasNextPage && (
              <Button
                type="button"
                variant="secondary"
                className="self-center"
                disabled={conversations.isFetchingNextPage}
                onClick={() => void conversations.fetchNextPage()}
              >
                {t("more")}
              </Button>
            )}
          </section>
          <SpaceMembersEditor space={current} />
        </div>
      </main>

      <ConfirmDialog
        open={confirmOpen}
        title={t("deleteTitle")}
        description={t("deleteDescription", { name: current.name })}
        confirmLabel={t("delete")}
        cancelLabel={t("cancel")}
        destructive
        onConfirm={() => {
          setConfirmOpen(false);
          remove.mutate(undefined, { onSuccess: () => router.replace("/spaces") });
        }}
        onCancel={() => setConfirmOpen(false)}
      />
    </div>
  );
}
