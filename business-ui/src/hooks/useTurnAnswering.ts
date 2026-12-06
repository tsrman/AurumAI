import { useCallback } from "react";
import { useAuth } from "@/providers/AuthProvider";
import type { QuestionResponse, TurnSnapshotResponse } from "@/types/chat";

/** Only whoever sent a turn answers its questions; the others are told who that is. */
export function useTurnAnswering(turn: TurnSnapshotResponse | null) {
  const me = useAuth().user?.userId;
  return useCallback(
    (question: QuestionResponse): { canAnswer?: boolean; askedOf?: string } => {
      const sender = turn?.actor;
      if (!sender || question.turnId !== turn.turnId) return {};
      return sender.id === me ? { canAnswer: true } : { canAnswer: false, askedOf: sender.name };
    },
    [turn, me]
  );
}
