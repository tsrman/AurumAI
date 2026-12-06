"use client";

import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { User, Users, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { SHARE_SEARCH_MINIMUM, useRecipientSearch, useShares } from "@/hooks/useSharing";
import { useErrorMessage } from "@/lib/errors";
import { recipientsOf, type ConversationShare, type ShareRole } from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";

const SEARCH_DELAY_MS = 300;

/** The whole set of shares with one recipient moved to another role. */
function withRole(shares: ConversationShare[], shareId: string, role: ShareRole) {
  return recipientsOf(shares.map((share) => (share.id === shareId ? { ...share, role } : share)));
}

function Person({ group, name, detail }: { group: boolean; name: string; detail?: string }) {
  const Icon = group ? Users : User;
  return (
    <>
      <Icon className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
      <span className="min-w-0 flex-1 truncate">
        {name}
        {detail && <span className="ml-2 text-xs text-aurum-text-3">{detail}</span>}
      </span>
    </>
  );
}

/** Who may read a conversation. */
export function ShareDialog({ conversationId, onClose }: { conversationId: string; onClose: () => void }) {
  const t = useTranslations("sharing.dialog");
  const errorMessage = useErrorMessage();
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  // Someone who may no longer share can still see and end what is shared.
  const maySearch = useAuth().hasCapability("conversations.share");
  const { shares, replace, remove } = useShares(conversationId);
  const [term, setTerm] = useState("");
  const [search, setSearch] = useState("");
  const found = useRecipientSearch(search);

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(term), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [term]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  if (typeof document === "undefined") return null;

  const current = shares.data ?? [];
  const kept = recipientsOf(current);
  const everyone = [...kept.userIds, ...kept.participantUserIds];
  const everyGroup = [...kept.groupIds, ...kept.participantGroupIds];
  // The whole set is sent, so nothing is changed before the current one is known.
  const busy = !shares.isSuccess || shares.isFetching || replace.isPending || remove.isPending;
  const failure = replace.error ?? remove.error ?? shares.error ?? found.error;
  const searching = term.trim().length >= SHARE_SEARCH_MINIMUM && search === term;
  const matches = searching && found.data
    ? [
        ...found.data.users
          .filter((user) => !everyone.includes(user.id))
          .map((user) => ({ id: user.id, name: user.name, detail: user.email, group: false })),
        ...found.data.groups
          .filter((group) => !everyGroup.includes(group.id))
          .map((group) => ({ id: group.id, name: group.name, detail: t("group"), group: true })),
      ]
    : [];

  function add(match: { id: string; group: boolean }) {
    replace.mutate(
      {
        ...kept,
        userIds: match.group ? kept.userIds : [...kept.userIds, match.id],
        groupIds: match.group ? [...kept.groupIds, match.id] : kept.groupIds,
      },
      { onSuccess: () => setTerm("") }
    );
  }

  return createPortal(
    // Portalled events still bubble through the React tree, to the row that opened the dialog.
    <div onClick={(e) => e.stopPropagation()}>
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onClose} aria-hidden="true" />
      <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center p-4">
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          className="pointer-events-auto flex max-h-full w-full max-w-md flex-col gap-3 rounded-card border border-aurum-border bg-aurum-surface p-5 shadow-drawer"
        >
          <h2 id={titleId} className="text-base font-semibold text-aurum-text">
            {t("title")}
          </h2>
          <p className="text-sm text-aurum-text-2">{t("disclosure")}</p>
          {failure && (
            <p role="alert" className="text-sm text-aurum-err-fg">
              {errorMessage(failure)}
            </p>
          )}

          {maySearch && (
            <div className="flex flex-col gap-1">
              <input
                type="search"
                value={term}
                onChange={(e) => setTerm(e.target.value)}
                aria-label={t("search")}
                placeholder={t("search")}
                className="rounded-input border border-aurum-border bg-aurum-bg px-3 py-2 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
              />
              {searching && found.data && matches.length === 0 && (
                <p role="status" className="px-1 text-sm text-aurum-text-3">
                  {t("noMatches")}
                </p>
              )}
              <div className="flex max-h-40 flex-col overflow-y-auto">
                {matches.map((match) => (
                  <button
                    key={match.id}
                    type="button"
                    disabled={busy}
                    onClick={() => add(match)}
                    aria-label={t("add", { name: match.name })}
                    className="flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-aurum-text hover:bg-aurum-surface-3 focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
                  >
                    <Person group={match.group} name={match.name} detail={match.detail} />
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="flex min-h-0 flex-col gap-1 overflow-y-auto">
            <h3 className="text-sm font-medium text-aurum-text-2">{t("current")}</h3>
            {shares.isSuccess && current.length === 0 && (
              <p className="text-sm text-aurum-text-3">{t("nobody")}</p>
            )}
            <ul className="flex flex-col">
              {current.map((share) => {
                const name = share.user?.name ?? share.group?.name ?? "";
                return (
                  <li key={share.id} className="flex items-center gap-2 px-1 py-1 text-sm text-aurum-text">
                    <Person group={Boolean(share.group)} name={name} detail={share.user?.email ?? t("group")} />
                    <select
                      value={share.role}
                      // Raising a role needs the right to share; lowering one does not.
                      disabled={busy || (!maySearch && share.role === "viewer")}
                      onChange={(e) => replace.mutate(withRole(current, share.id, e.target.value as ShareRole))}
                      aria-label={t("role", { name })}
                      className="rounded-input border border-aurum-border bg-aurum-bg px-2 py-1 text-xs text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
                    >
                      <option value="viewer">{t("viewer")}</option>
                      <option value="participant">{t("participant")}</option>
                    </select>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => remove.mutate(share.id)}
                      aria-label={t("remove", { name })}
                      className="rounded p-1 text-aurum-text-3 hover:bg-aurum-surface-3 hover:text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
                    >
                      <X className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="flex justify-end">
            <Button ref={closeRef} type="button" variant="secondary" onClick={onClose}>
              {t("close")}
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
