"use client";

import { SharedConversations } from "@/components/sharing/SharedConversations";
import { AdminGate } from "@/components/ui";

export default function AdminSharingPage() {
  return <AdminGate>{({ canWrite }) => <SharedConversations canWrite={canWrite} />}</AdminGate>;
}
