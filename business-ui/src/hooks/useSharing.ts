"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listSharedConversations,
  listShares,
  removeShare,
  replaceShares,
  searchRecipients,
  type Recipients,
} from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";

export const SHARE_SEARCH_MINIMUM = 2;

export function useShares(conversationId: string) {
  const queryClient = useQueryClient();
  const key = ["conversation-shares", conversationId] as const;
  const shares = useQuery({ queryKey: key, queryFn: () => listShares(conversationId), staleTime: 0 });
  // The owner's lists mark what is shared. A refused change refreshes too: the refusal
  // may come from a change made elsewhere.
  const onSettled = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
    ]);
  const replace = useMutation({
    mutationFn: (recipients: Recipients) => replaceShares(conversationId, recipients),
    onSettled,
  });
  const remove = useMutation({
    mutationFn: (shareId: string) => removeShare(conversationId, shareId),
    onSettled,
  });
  return { shares, replace, remove };
}

export function useRecipientSearch(term: string) {
  const search = term.trim();
  return useQuery({
    queryKey: ["share-recipients", search],
    queryFn: () => searchRecipients(search),
    enabled: search.length >= SHARE_SEARCH_MINIMUM,
  });
}

export function useSharedConversations() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: ["shared-conversations"],
    queryFn: ({ pageParam }: { pageParam?: string }) => listSharedConversations(pageParam),
    getNextPageParam: (last) => (last.pagination.hasMore ? last.pagination.cursor : undefined),
    initialPageParam: undefined,
    enabled: isAuthenticated,
    staleTime: 0,
  });
}
