"use client";

import { use } from "react";
import { SharedConversationView } from "@/components/aurum/sharing/SharedConversationView";

export default function SharedConversationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <SharedConversationView key={id} conversationId={id} />;
}
