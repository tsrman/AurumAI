"use client";

import { HistoryList } from "@/components/aurum/history/HistoryList";
import { HistoryPageFrame } from "@/components/aurum/sharing/HistoryPageFrame";

export default function HistoryPage() {
  return (
    <HistoryPageFrame tab="mine">
      <HistoryList />
    </HistoryPageFrame>
  );
}
