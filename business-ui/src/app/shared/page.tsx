"use client";

import { HistoryPageFrame } from "@/components/aurum/sharing/HistoryPageFrame";
import { SharedList } from "@/components/aurum/sharing/SharedList";

export default function SharedWithMePage() {
  return (
    <HistoryPageFrame tab="shared">
      <SharedList />
    </HistoryPageFrame>
  );
}
