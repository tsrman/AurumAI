import { api } from "@/lib/api";
import { type ErrorMessageKey } from "@/lib/errors";
import { explained } from "@/lib/refusals";
import type { SharedGroup, SharedUser } from "@/lib/sharing-api";
import type { ApiResponse } from "@/types/api";
import type { ConversationResponse, PersonName } from "@/types/chat";

export type SpaceRole = "manager" | "participant" | "viewer";

export interface Space {
  id: string;
  name: string;
  /** The strongest role the person's own name and their groups give them. */
  role: SpaceRole;
  memberCount: number;
  conversationCount: number;
  createdAt: string;
}

export interface SpaceMember {
  id: string;
  role: SpaceRole;
  user: SharedUser | null;
  group: SharedGroup | null;
  createdAt: string;
}

/** The whole set of members, as the server takes it. A group is never a manager. */
export interface SpaceMembers {
  managerUserIds: string[];
  participantUserIds: string[];
  participantGroupIds: string[];
  viewerUserIds: string[];
  viewerGroupIds: string[];
}

export type SpaceConversation = ConversationResponse & {
  owner: PersonName;
  access: "owner" | "participant" | "viewer";
};

export function membersOf(members: SpaceMember[]): SpaceMembers {
  const ids = (role: SpaceRole, of: "user" | "group") =>
    members.flatMap((member) => (member.role === role && member[of] ? [member[of]!.id] : []));
  return {
    managerUserIds: ids("manager", "user"),
    participantUserIds: ids("participant", "user"),
    participantGroupIds: ids("participant", "group"),
    viewerUserIds: ids("viewer", "user"),
    viewerGroupIds: ids("viewer", "group"),
  };
}

/** Whether the role may put conversations in the space and take part in them. */
export const mayPutIn = (role: SpaceRole) => role !== "viewer";

const REFUSALS: Record<string, ErrorMessageKey> = {
  space_not_found: "spaceNotFound",
  space_manager_only: "spaceManagerOnly",
  space_not_member: "spaceNotMember",
  space_member_not_found: "spaceMemberNotFound",
  space_member_limit: "spaceMemberLimit",
  space_role_conflict: "spaceRoleConflict",
  space_last_manager: "spaceLastManager",
  space_conversation_not_allowed: "forbidden",
  conversation_in_space: "conversationInSpace",
};

export async function listSpaces(): Promise<Space[]> {
  return (await api.get("spaces").json<ApiResponse<Space[]>>()).data;
}

export async function getSpace(spaceId: string): Promise<Space> {
  return (await explained(api.get(`spaces/${spaceId}`).json<ApiResponse<Space>>(), REFUSALS)).data;
}

export async function createSpace(name: string): Promise<Space> {
  return (await explained(api.post("spaces", { json: { name } }).json<ApiResponse<Space>>(), REFUSALS)).data;
}

export async function renameSpace(spaceId: string, name: string): Promise<Space> {
  return (
    await explained(api.patch(`spaces/${spaceId}`, { json: { name } }).json<ApiResponse<Space>>(), REFUSALS)
  ).data;
}

export async function deleteSpace(spaceId: string): Promise<void> {
  await explained(api.delete(`spaces/${spaceId}`), REFUSALS);
}

export async function listSpaceMembers(spaceId: string): Promise<SpaceMember[]> {
  return (
    await explained(api.get(`spaces/${spaceId}/members`).json<ApiResponse<SpaceMember[]>>(), REFUSALS)
  ).data;
}

/** The whole set: whoever is left out leaves the space. */
export async function replaceSpaceMembers(spaceId: string, members: SpaceMembers): Promise<SpaceMember[]> {
  return (
    await explained(
      api.put(`spaces/${spaceId}/members`, { json: members }).json<ApiResponse<SpaceMember[]>>(),
      REFUSALS
    )
  ).data;
}

export async function removeSpaceMember(spaceId: string, memberId: string): Promise<void> {
  await explained(api.delete(`spaces/${spaceId}/members/${memberId}`), REFUSALS);
}

export async function listSpaceConversations(
  spaceId: string,
  cursor?: string
): Promise<{ data: SpaceConversation[]; pagination: { cursor?: string; hasMore: boolean } }> {
  const response = await explained(
    api
      .get(`spaces/${spaceId}/conversations`, { searchParams: cursor ? { cursor } : {} })
      .json<ApiResponse<SpaceConversation[]> & { pagination: { cursor?: string; hasMore: boolean } }>(),
    REFUSALS
  );
  return { data: response.data, pagination: response.pagination };
}

export async function putConversationInSpace(conversationId: string, spaceId: string): Promise<Space> {
  return (
    await explained(
      api.put(`conversations/${conversationId}/space`, { json: { spaceId } }).json<ApiResponse<Space>>(),
      REFUSALS
    )
  ).data;
}

export async function takeConversationOutOfSpace(conversationId: string): Promise<void> {
  await explained(api.delete(`conversations/${conversationId}/space`), REFUSALS);
}
