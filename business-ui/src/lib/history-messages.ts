import { toolCallsFromHistory } from "@/lib/chat-api";
import { filesFrom } from "@/lib/files-api";
import { previewsFrom } from "@/lib/previews-api";
import { imageIdsFrom } from "@/lib/images-api";
import type { Message, Source } from "@/types/aurum";
import type { MessageResponse } from "@/types/chat";

/** A stored message as the message list shows it. */
export function mapMessageToUIMessage(
  msg: MessageResponse,
  sources: Source[] = []
): Message {
  if (msg.role === "user") {
    return {
      id: msg.id,
      role: "user",
      content: msg.content ?? "",
      images: imageIdsFrom(msg.imageIds),
      files: filesFrom(msg.files),
    };
  }

  return {
    id: msg.id,
    role: "assistant",
    agentId: "general",
    thinking: "",
    tools: toolCallsFromHistory(msg.toolCalls, msg.toolResults),
    content: msg.content ?? "",
    widgets: [],
    sources,
    images: imageIdsFrom(msg.imageIds),
    files: filesFrom(msg.files),
    previews: previewsFrom(msg.previews),
    thinkingShown: "",
    contentShown: msg.content ?? "",
    phase: "done",
    thinkingOpen: false,
    thinkingSeconds: 0,
    startedAt: new Date(msg.createdAt).getTime(),
    faithfulnessScore: msg.faithfulnessScore,
    faithfulnessReason: msg.faithfulnessReason,
    failed: msg.failed === true,
  };
}
