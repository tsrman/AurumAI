"use client";

import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { useConversationSpace, useSpaces } from "@/hooks/useSpaces";
import { useErrorMessage } from "@/lib/errors";
import { mayPutIn } from "@/lib/spaces-api";

/** Puts one's own conversation in a space, or takes it out of the one it is in. Says first that
 * every member of the space will read it. */
export function AddToSpaceDialog({
  conversationId,
  space,
  onClose,
}: {
  conversationId: string;
  space: { id: string; name: string } | null;
  onClose: () => void;
}) {
  const t = useTranslations("spaces.add");
  const errorMessage = useErrorMessage();
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const spaces = useSpaces();
  const { put, takeOut } = useConversationSpace(conversationId);
  const [chosen, setChosen] = useState("");
  const choices = (spaces.data ?? []).filter((candidate) => mayPutIn(candidate.role));
  const busy = put.isPending || takeOut.isPending;
  const failure = put.error ?? takeOut.error ?? spaces.error;

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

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
          {failure && (
            <p role="alert" className="text-sm text-aurum-err-fg">
              {errorMessage(failure)}
            </p>
          )}

          {space ? (
            <div className="flex flex-col gap-2">
              <p className="text-sm text-aurum-text">{t("inSpace", { name: space.name })}</p>
              <Button
                type="button"
                variant="secondary"
                disabled={busy}
                onClick={() => takeOut.mutate(undefined, { onSuccess: onClose })}
              >
                {t("takeOut")}
              </Button>
            </div>
          ) : (
            <>
              <p className="text-sm text-aurum-text-2">{t("disclosure")}</p>
              {spaces.data && choices.length === 0 ? (
                <p className="text-sm text-aurum-text-3">{t("none")}</p>
              ) : (
                <div className="flex flex-col gap-2">
                  <label className="flex flex-col gap-1 text-sm text-aurum-text-2">
                    {t("choose")}
                    <select
                      value={chosen}
                      onChange={(e) => setChosen(e.target.value)}
                      className="rounded-input border border-aurum-border bg-aurum-bg px-2 py-2 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
                    >
                      <option value="" />
                      {choices.map((choice) => (
                        <option key={choice.id} value={choice.id}>
                          {choice.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    type="button"
                    disabled={busy || !chosen}
                    onClick={() => put.mutate(chosen, { onSuccess: onClose })}
                  >
                    {t("put")}
                  </Button>
                </div>
              )}
            </>
          )}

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
