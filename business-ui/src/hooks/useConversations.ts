"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { listConversations } from "@/lib/chat-api";

export function useConversations(options?: { limit?: number; enabled?: boolean; folder?: string }) {
  const limit = options?.limit ?? 20;
  const folder = options?.folder;
  return useInfiniteQuery({
    queryKey: ["conversations", { limit, folder }],
    queryFn: ({ pageParam }: { pageParam?: string }) =>
      folder ? listConversations(pageParam, limit, folder) : listConversations(pageParam, limit),
    getNextPageParam: (lastPage) => {
      if (!lastPage.pagination?.hasMore) return undefined;
      return lastPage.pagination.cursor;
    },
    initialPageParam: undefined,
    enabled: options?.enabled ?? true,
  });
}
