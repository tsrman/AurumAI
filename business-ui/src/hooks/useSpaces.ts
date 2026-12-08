"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createSpace,
  deleteSpace,
  getSpace,
  listSpaceConversations,
  listSpaceMembers,
  listSpaces,
  putConversationInSpace,
  removeSpaceMember,
  renameSpace,
  replaceSpaceMembers,
  takeConversationOutOfSpace,
  type SpaceMembers,
} from "@/lib/spaces-api";
import { useAuth } from "@/providers/AuthProvider";

const SPACES = ["spaces"] as const;

export function useSpaces() {
  const { isAuthenticated } = useAuth();
  return useQuery({ queryKey: SPACES, queryFn: listSpaces, enabled: isAuthenticated, staleTime: 0 });
}

export function useSpace(spaceId: string) {
  return useQuery({ queryKey: [...SPACES, spaceId], queryFn: () => getSpace(spaceId), staleTime: 0 });
}

export function useCreateSpace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => createSpace(name),
    onSettled: () => queryClient.invalidateQueries({ queryKey: SPACES }),
  });
}

/** Renaming and deleting one space. A refused change refreshes too: it may come from a change made elsewhere. */
export function useSpaceActions(spaceId: string) {
  const queryClient = useQueryClient();
  const onSettled = () => queryClient.invalidateQueries({ queryKey: SPACES });
  const rename = useMutation({ mutationFn: (name: string) => renameSpace(spaceId, name), onSettled });
  const remove = useMutation({ mutationFn: () => deleteSpace(spaceId), onSettled });
  return { rename, remove };
}

export function useSpaceMembers(spaceId: string) {
  const queryClient = useQueryClient();
  const key = ["space-members", spaceId] as const;
  const members = useQuery({ queryKey: key, queryFn: () => listSpaceMembers(spaceId), staleTime: 0 });
  const onSettled = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: SPACES }),
    ]);
  const replace = useMutation({
    mutationFn: (set: SpaceMembers) => replaceSpaceMembers(spaceId, set),
    onSettled,
  });
  const remove = useMutation({ mutationFn: (memberId: string) => removeSpaceMember(spaceId, memberId), onSettled });
  return { members, replace, remove };
}

export function useSpaceConversations(spaceId: string) {
  return useInfiniteQuery({
    queryKey: ["space-conversations", spaceId],
    queryFn: ({ pageParam }: { pageParam?: string }) => listSpaceConversations(spaceId, pageParam),
    getNextPageParam: (last) => (last.pagination.hasMore ? last.pagination.cursor : undefined),
    initialPageParam: undefined,
    staleTime: 0,
  });
}

/** Putting one's own conversation in a space and taking it out; the lists that mention it are refreshed. */
export function useConversationSpace(conversationId: string) {
  const queryClient = useQueryClient();
  const onSettled = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      queryClient.invalidateQueries({ queryKey: SPACES }),
      queryClient.invalidateQueries({ queryKey: ["space-conversations"] }),
    ]);
  const put = useMutation({
    mutationFn: (spaceId: string) => putConversationInSpace(conversationId, spaceId),
    onSettled,
  });
  const takeOut = useMutation({ mutationFn: () => takeConversationOutOfSpace(conversationId), onSettled });
  return { put, takeOut };
}
