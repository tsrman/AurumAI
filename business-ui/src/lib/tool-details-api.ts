import { api } from "./api";
import type { ApiResponse } from "@/types/api";

/** One call of a turn that has details to open. */
export interface ToolDetailSummary {
  callId: string;
  tool: string;
  status: string;
  durationMs?: number | null;
}

/** What was asked and what came back, cleaned of credentials and cut on the server. */
export interface ToolDetail extends ToolDetailSummary {
  arguments?: string | null;
  output?: string | null;
  argumentsTruncated: boolean;
  outputTruncated: boolean;
}

const path = (conversationId: string, turnId: string) =>
  `conversations/${conversationId}/turns/${turnId}/tool-details`;

/** The calls of the turn that the caller may open: the sender's own, nobody else's. */
export async function listToolDetails(
  conversationId: string,
  turnId: string
): Promise<ToolDetailSummary[]> {
  const response = await api
    .get(path(conversationId, turnId))
    .json<ApiResponse<ToolDetailSummary[]>>();
  return response.data;
}

export async function getToolDetail(
  conversationId: string,
  turnId: string,
  callId: string
): Promise<ToolDetail> {
  const response = await api
    .get(`${path(conversationId, turnId)}/${encodeURIComponent(callId)}`)
    .json<ApiResponse<ToolDetail>>();
  return response.data;
}
