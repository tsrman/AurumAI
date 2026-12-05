"use client";

import { useQuery } from "@tanstack/react-query";
import { getChatAgents } from "@/lib/chat-api";
import { useAuth } from "@/providers/AuthProvider";

/** Agents the backend would accept a turn for now (Hermes Agent). */
export function useChatAgents(options?: { enabled?: boolean }) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: ["chat-agents"],
    queryFn: getChatAgents,
    // Before sign-in is ready the request would go without a token and be refused.
    enabled: isAuthenticated && (options?.enabled ?? true),
    staleTime: 60_000,
  });
}
