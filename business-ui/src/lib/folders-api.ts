import { api } from "@/lib/api";
import { type ErrorMessageKey } from "@/lib/errors";
import { explained } from "@/lib/refusals";
import type { ApiResponse } from "@/types/api";
import type { ConversationResponse } from "@/types/chat";

export interface ConversationFolder {
  id: string;
  name: string;
  parentId: string | null;
  conversationCount: number;
}

export const FOLDER_NAME_LIMIT = 100;

const REFUSALS: Record<string, ErrorMessageKey> = {
  folder_name_taken: "folderNameTaken",
  folder_limit: "folderLimit",
  folder_too_deep: "folderTooDeep",
};

export async function listFolders(): Promise<ConversationFolder[]> {
  const response = await api
    .get("conversation-folders")
    .json<ApiResponse<ConversationFolder[]>>();
  return response.data;
}

export async function createFolder(payload: {
  name: string;
  parentId: string | null;
}): Promise<ConversationFolder> {
  const response = await explained(
    api.post("conversation-folders", { json: payload }).json<ApiResponse<ConversationFolder>>(),
    REFUSALS
  );
  return response.data;
}

export async function updateFolder(
  id: string,
  payload: { name?: string; parentId?: string | null }
): Promise<ConversationFolder> {
  const response = await explained(
    api.patch(`conversation-folders/${id}`, { json: payload }).json<ApiResponse<ConversationFolder>>(),
    REFUSALS
  );
  return response.data;
}

export async function deleteFolder(id: string): Promise<void> {
  await api.delete(`conversation-folders/${id}`);
}

export async function fileConversation(
  conversationId: string,
  folderId: string | null
): Promise<ConversationResponse> {
  const response = await api
    .put(`conversations/${conversationId}/folder`, { json: { folderId } })
    .json<ApiResponse<ConversationResponse>>();
  return response.data;
}
