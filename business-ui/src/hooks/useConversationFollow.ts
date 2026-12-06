"use client";

import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { LIVE_INTERVAL_MS } from "@/lib/live";
import { getConversationHead } from "@/lib/sharing-api";

/** Tells the owner of a shared conversation that someone else wrote in it: one small request
 * each interval, however short the turn was. Whether the conversation is shared is read from
 * the same request, which is read again when the sharing changes. What this page writes
 * itself (`busy`) is noted but not reported. */
export function useConversationFollow(
  conversationId: string | null,
  busy: boolean,
  onMoved: () => void,
  intervalMs: number = LIVE_INTERVAL_MS
) {
  const head = useQuery({
    // Under "conversations", which sharing changes invalidate.
    queryKey: ["conversations", "head", conversationId],
    queryFn: () => getConversationHead(conversationId as string),
    enabled: Boolean(conversationId),
    refetchInterval: (query) => (query.state.data?.shared ? intervalMs : false),
    retry: false,
    gcTime: 0,
  });
  const latest = head.data?.lastMessageAt;
  const seen = useRef<{ id: string | null; at: string | null | undefined }>({ id: null, at: undefined });
  const report = useRef(onMoved);
  useEffect(() => {
    report.current = onMoved;
  });
  useEffect(() => {
    if (latest === undefined) return;
    const previous = seen.current;
    seen.current = { id: conversationId, at: latest };
    if (previous.id === conversationId && previous.at !== undefined && previous.at !== latest && !busy) {
      report.current();
    }
  }, [latest, conversationId, busy]);
}
