"use client";

import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import { Folder } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { cn } from "@/lib/utils";
import type { FolderChoice } from "./tree";

export interface FolderPickerDialogProps {
  title: string;
  choices: FolderChoice[];
  currentId: string | null;
  busy?: boolean;
  error?: string | null;
  onPick: (folderId: string | null) => void;
  onCancel: () => void;
}

/** A list of destinations. It is also the keyboard and touch way to move things. */
export function FolderPickerDialog({
  title,
  choices,
  currentId,
  busy = false,
  error,
  onPick,
  onCancel,
}: FolderPickerDialogProps) {
  const t = useTranslations("folders");
  const titleId = useId();
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    cancelRef.current?.focus();
  }, []);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onCancel();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onCancel]);

  if (typeof document === "undefined") return null;

  return createPortal(
    // Portalled events still bubble through the React tree, to the row that opened the dialog.
    <div onClick={(e) => e.stopPropagation()}>
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onCancel} aria-hidden="true" />
      <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center p-4">
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          className="pointer-events-auto flex max-h-full w-full max-w-sm flex-col rounded-card border border-aurum-border bg-aurum-surface p-5 shadow-drawer"
        >
          <h2 id={titleId} className="text-base font-semibold text-aurum-text">
            {title}
          </h2>
          {error && (
            <p role="alert" className="mt-2 text-sm text-aurum-err-fg">
              {error}
            </p>
          )}
          <div className="mt-3 flex min-h-0 flex-col gap-1 overflow-y-auto">
            {choices.map((choice) => (
              <button
                key={choice.id ?? "none"}
                type="button"
                disabled={busy || choice.id === currentId}
                onClick={() => onPick(choice.id)}
                className={cn(
                  "flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-aurum-text",
                  "hover:bg-aurum-surface-3 focus:outline-none focus:ring-2 focus:ring-aurum-accent/50",
                  "disabled:cursor-default disabled:opacity-60",
                  choice.depth === 1 && "pl-8"
                )}
              >
                {choice.id !== null && (
                  <Folder className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
                )}
                <span className="truncate">{choice.label}</span>
                {choice.id === currentId && (
                  <span className="ml-auto shrink-0 text-xs text-aurum-text-3">{t("current")}</span>
                )}
              </button>
            ))}
          </div>
          <div className="mt-4 flex justify-end">
            <Button ref={cancelRef} type="button" variant="secondary" onClick={onCancel}>
              {t("cancel")}
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
