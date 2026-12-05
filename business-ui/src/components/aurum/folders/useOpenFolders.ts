"use client";

import { useCallback, useState } from "react";

function stored(key: string): string[] {
  try {
    const value: unknown = JSON.parse(window.localStorage.getItem(key) ?? "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

/** Which folders are expanded, remembered in this browser for each user. */
export function useOpenFolders(userId: string) {
  const key = `aurum.folders.open.${userId}`;
  const [state, setState] = useState(() => ({ key, ids: stored(key) }));
  const ids = state.key === key ? state.ids : stored(key);

  const setOpen = useCallback(
    (id: string, open: boolean) => {
      const others = stored(key).filter((other) => other !== id);
      const next = open ? [...others, id] : others;
      try {
        window.localStorage.setItem(key, JSON.stringify(next));
      } catch {
        // Storage may be refused; the folders then only stay open until a reload.
      }
      setState({ key, ids: next });
    },
    [key]
  );

  return { isOpen: (id: string) => ids.includes(id), setOpen };
}
