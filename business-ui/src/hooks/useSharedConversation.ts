"use client";

import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { questionKeys, useQuestions } from "@/hooks/useQuestions";
import { LIVE_INTERVAL_MS } from "@/lib/live";
import { getConversation } from "@/lib/chat-api";
import { mapMessageToUIMessage } from "@/lib/history-messages";
import { getConversationHead } from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";
import { loadSourcesForMessage } from "@/lib/web-sources-api";

const GONE = new Set([403, 404, 410]);

function accessEnded(error: unknown): boolean {
  const status = (error as { response?: { status?: number } } | null)?.response?.status;
  return status !== undefined && GONE.has(status);
}

async function load(conversationId: string) {
  const { conversation, messages } = await getConversation(conversationId);
  const sources = await Promise.all(
    messages.map((message) => loadSourcesForMessage(conversationId, message))
  );
  return {
    conversation,
    messages: messages.map((message, index) => ({
      ...mapMessageToUIMessage(message, sources[index]),
      createdAt: message.createdAt,
      ...(message.role === "user" && message.author ? { authorName: message.author.name } : {}),
    })),
  };
}

/** Someone else's conversation, kept up to date while the page is visible. It stays out of
 * the chat's own state, so that nothing treats it as the reader's. */
export function useSharedConversation(conversationId: string) {
  const queryClient = useQueryClient();
  // A reload or a followed link renders this page before the session is restored.
  const { isAuthenticated } = useAuth();
  const full = useQuery({
    queryKey: ["shared-conversation", conversationId],
    queryFn: () => load(conversationId),
    enabled: isAuthenticated,
    retry: false,
    // Nothing of it is kept once the page is left: access may have ended meanwhile.
    gcTime: 0,
  });
  // One small request each interval; the messages are loaded again only after a change.
  // react-query holds the interval while the page is hidden.
  const head = useQuery({
    queryKey: ["shared-conversation", conversationId, "head"],
    queryFn: () => getConversationHead(conversationId),
    // Whoever the conversation is shared with follows it: a participant's own turns too.
    enabled: full.isSuccess && full.data.conversation.access !== "owner",
    refetchInterval: LIVE_INTERVAL_MS,
    retry: false,
    gcTime: 0,
  });
  const { questions, hasActiveTurn, activeTurn, answer } = useQuestions(isAuthenticated ? conversationId : null);

  const latest = head.data?.lastMessageAt;
  const shown = full.data?.conversation.lastMessageAt;
  const { refetch } = full;
  useEffect(() => {
    if (latest === undefined || latest === shown) return;
    void refetch();
    void queryClient.invalidateQueries({ queryKey: questionKeys.list(conversationId) });
    void queryClient.invalidateQueries({ queryKey: questionKeys.activeTurn(conversationId) });
  }, [latest, shown, refetch, queryClient, conversationId]);

  // A turn that ends without a new message, such as a cancelled one, still changes the page.
  const answering = useRef(false);
  useEffect(() => {
    if (answering.current && !hasActiveTurn) void refetch();
    answering.current = hasActiveTurn;
  }, [hasActiveTurn, refetch]);

  const ended = accessEnded(full.error) || accessEnded(head.error);
  return {
    data: ended ? undefined : full.data,
    questions: ended ? [] : questions,
    hasActiveTurn,
    activeTurn,
    answer,
    refresh: refetch,
    accessEnded: ended,
    error: ended || full.data ? null : full.error,
  };
}
