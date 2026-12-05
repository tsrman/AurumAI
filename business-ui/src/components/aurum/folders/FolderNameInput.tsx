"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { FOLDER_NAME_LIMIT } from "@/lib/folders-api";

/** An inline folder name. Enter or leaving the field saves, Escape gives up. A refused name
 * stays in the field for another try. */
export function FolderNameInput({
  initial = "",
  onSubmit,
  onDone,
}: {
  initial?: string;
  onSubmit: (name: string) => Promise<unknown>;
  onDone: () => void;
}) {
  const t = useTranslations("folders");
  const [value, setValue] = useState(initial);
  // Enter and the blur it can cause must not save twice.
  const saving = useRef(false);

  async function save() {
    if (saving.current) return;
    const name = value.trim();
    if (!name || name === initial) {
      onDone();
      return;
    }
    saving.current = true;
    try {
      await onSubmit(name);
      onDone();
    } catch {
      saving.current = false;
    }
  }

  return (
    <input
      type="text"
      value={value}
      maxLength={FOLDER_NAME_LIMIT}
      autoFocus
      aria-label={t("name")}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => void save()}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          void save();
        } else if (e.key === "Escape") {
          e.preventDefault();
          saving.current = true;
          onDone();
        }
      }}
      className="min-w-0 flex-1 rounded border border-aurum-border bg-aurum-bg px-2 py-1 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
    />
  );
}
