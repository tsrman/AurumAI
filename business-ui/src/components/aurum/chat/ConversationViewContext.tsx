"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useAppShell } from "@/hooks/useAppShell";

const ReadOnlyConversation = createContext<string | null>(null);

/** Shows a conversation that is not the reader's: what is inside reads its content from
 * this conversation, not from the one open in the chat, and offers nothing that writes. */
export function ReadOnlyConversationProvider({
  conversationId,
  children,
}: {
  conversationId: string;
  children: ReactNode;
}) {
  return <ReadOnlyConversation.Provider value={conversationId}>{children}</ReadOnlyConversation.Provider>;
}

/** Whether what is shown belongs to someone else, so nothing in it may write. */
export function useIsReadOnly(): boolean {
  return useContext(ReadOnlyConversation) !== null;
}

export function useViewedConversation(): { conversationId: string | null; readOnly: boolean } {
  const viewed = useContext(ReadOnlyConversation);
  const { activeConversationId } = useAppShell();
  return useMemo(
    () => ({ conversationId: viewed ?? activeConversationId, readOnly: viewed !== null }),
    [viewed, activeConversationId]
  );
}
