"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createFolder,
  deleteFolder,
  fileConversation,
  listFolders,
  updateFolder,
} from "@/lib/folders-api";
import { useAuth } from "@/providers/AuthProvider";

export const FOLDERS_KEY = ["conversation-folders"] as const;

export function useFolders() {
  const { isAuthenticated } = useAuth();
  return useQuery({ queryKey: FOLDERS_KEY, queryFn: listFolders, enabled: isAuthenticated });
}

export function useFolderActions() {
  const queryClient = useQueryClient();
  // A folder change moves conversations between lists and changes the counts. A refused
  // change refreshes too: the refusal may come from a change made in another tab.
  const onSettled = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: FOLDERS_KEY }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
    ]);
  const create = useMutation({ mutationFn: createFolder, onSettled });
  const update = useMutation({
    mutationFn: ({ id, ...change }: { id: string; name?: string; parentId?: string | null }) =>
      updateFolder(id, change),
    onSettled,
  });
  const remove = useMutation({ mutationFn: deleteFolder, onSettled });
  const file = useMutation({
    mutationFn: ({ conversationId, folderId }: { conversationId: string; folderId: string | null }) =>
      fileConversation(conversationId, folderId),
    onSettled,
  });
  return { create, update, remove, file };
}
