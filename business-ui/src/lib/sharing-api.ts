import { api } from "@/lib/api";
import { type ErrorMessageKey } from "@/lib/errors";
import { explained } from "@/lib/refusals";
import type { ApiResponse } from "@/types/api";
import type { ConversationResponse, PersonName } from "@/types/chat";

export interface SharedUser {
  id: string;
  name: string;
  email: string;
}

export interface SharedGroup {
  id: string;
  name: string;
}

export type ShareRole = "viewer" | "participant";

export interface ConversationShare {
  id: string;
  role: ShareRole;
  user: SharedUser | null;
  group: SharedGroup | null;
  createdAt: string;
}

/** Who may read, and who may also send messages. Nobody is in both lists. */
export interface Recipients {
  userIds: string[];
  groupIds: string[];
  participantUserIds: string[];
  participantGroupIds: string[];
}

/** The whole set the shares make up, as the server takes it. */
export function recipientsOf(shares: ConversationShare[]): Recipients {
  const ids = (role: ShareRole, of: "user" | "group") =>
    shares.flatMap((share) => (share.role === role && share[of] ? [share[of]!.id] : []));
  return {
    userIds: ids("viewer", "user"),
    groupIds: ids("viewer", "group"),
    participantUserIds: ids("participant", "user"),
    participantGroupIds: ids("participant", "group"),
  };
}

export type SharedConversation = ConversationResponse & { owner: PersonName };

export type CopiedConversation = ConversationResponse & {
  copiedFrom: string;
  replacedModel: string | null;
};

const TITLE_LIMIT = 500;

const REFUSALS: Record<string, ErrorMessageKey> = {
  share_limit: "shareLimit",
  share_not_allowed: "forbidden",
  share_recipient_not_found: "shareRecipientNotFound",
  share_role_conflict: "shareRoleConflict",
  share_participant_hermes: "shareParticipantHermes",
  copy_too_many_messages: "copyTooManyMessages",
  copy_too_many_files: "copyTooManyFiles",
  copy_too_large: "copyTooLarge",
  copy_model_unavailable: "copyModelUnavailable",
  copy_source_unavailable: "copySourceUnavailable",
  copy_storage_failed: "copyStorageFailed",
};

export async function listShares(conversationId: string): Promise<ConversationShare[]> {
  const response = await api
    .get(`conversations/${conversationId}/shares`)
    .json<ApiResponse<ConversationShare[]>>();
  return response.data;
}

/** The whole set: whoever is left out loses access. */
export async function replaceShares(
  conversationId: string,
  recipients: Recipients
): Promise<ConversationShare[]> {
  const response = await explained(
    api
      .put(`conversations/${conversationId}/shares`, { json: recipients })
      .json<ApiResponse<ConversationShare[]>>(),
    REFUSALS
  );
  return response.data;
}

export async function removeShare(conversationId: string, shareId: string): Promise<void> {
  await api.delete(`conversations/${conversationId}/shares/${shareId}`);
}

export async function searchRecipients(
  search: string
): Promise<{ users: SharedUser[]; groups: SharedGroup[] }> {
  const response = await api
    .get("share-recipients", { searchParams: { search } })
    .json<ApiResponse<{ users: SharedUser[]; groups: SharedGroup[] }>>();
  return response.data;
}

export async function listSharedConversations(
  cursor?: string
): Promise<{ data: SharedConversation[]; pagination: { cursor?: string; hasMore: boolean } }> {
  const response = await api
    .get("shared-conversations", { searchParams: cursor ? { cursor } : {} })
    .json<ApiResponse<SharedConversation[]> & { pagination: { cursor?: string; hasMore: boolean } }>();
  return { data: response.data, pagination: response.pagination };
}

/** One small request that tells whether a conversation has moved on. */
export async function getConversationHead(
  conversationId: string
): Promise<{
  lastMessageAt: string | null;
  shared?: boolean;
  space?: { id: string; name: string } | null;
}> {
  const response = await api
    .get(`conversations/${conversationId}`, { searchParams: { limit: 1 } })
    .json<ApiResponse<ConversationResponse>>();
  return {
    lastMessageAt: response.data.lastMessageAt,
    shared: response.data.shared,
    space: response.data.space ?? null,
  };
}

/** The title of a copy in the reader's language, within the length a title may have. */
export function copyTitle(
  title: string | null,
  fallback: string,
  mark: (title: string) => string
): string {
  // Counted in characters, as the server counts, so that none is split.
  const room = TITLE_LIMIT - [...mark("")].length;
  return mark([...(title || fallback)].slice(0, room).join(""));
}

export async function copyConversation(
  conversationId: string,
  title: string
): Promise<CopiedConversation> {
  const response = await explained(
    api
      // Copying objects takes longer than an ordinary request.
      .post(`conversations/${conversationId}/copy`, { json: { title }, timeout: 120000 })
      .json<ApiResponse<CopiedConversation>>(),
    REFUSALS
  );
  return response.data;
}
