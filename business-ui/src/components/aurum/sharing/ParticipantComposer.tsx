"use client";

import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Loader2, Square } from "lucide-react";
import { useTranslations } from "next-intl";
import { questionKeys } from "@/hooks/useQuestions";
import { cancelChat, StreamRefusedError, streamChat } from "@/lib/chat-api";
import type { ConversationResponse } from "@/types/chat";

const CONFLICT = 409;
const REFUSED = 403;

/** The box a participant writes in. A message is answered by what the owner set up for the
 * conversation, the model or agent, with the participant's own access. Nothing else of the
 * conversation is theirs to choose, so nothing else is offered. */
export function ParticipantComposer({
  conversation,
  waiting,
  ownTurn,
  onSent,
}: {
  conversation: ConversationResponse;
  /** Whose message is being answered, when it is not this participant's to send now. */
  waiting: string | null;
  /** Whether the turn being answered is this participant's own, which they may stop. */
  ownTurn: boolean;
  onSent: () => void;
}) {
  const t = useTranslations("sharing.participant");
  const queryClient = useQueryClient();
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [failure, setFailure] = useState<"busy" | "refused" | "other" | null>(null);
  // A second click lands before the button has been disabled.
  const inFlight = useRef(false);

  function send() {
    const content = text.trim();
    if (!content || waiting !== null || inFlight.current) return;
    inFlight.current = true;
    setSending(true);
    setFailure(null);
    const finish = () => {
      inFlight.current = false;
      setSending(false);
    };
    streamChat({
      conversation_id: conversation.id,
      messages: [{ role: "user", content }],
      model: conversation.model,
      ...(conversation.agentDefinitionId ? { agentDefinitionId: conversation.agentDefinitionId } : {}),
      onOpen: () => {
        setText("");
        void queryClient.invalidateQueries({ queryKey: questionKeys.activeTurn(conversation.id) });
        void queryClient.invalidateQueries({ queryKey: questionKeys.list(conversation.id) });
      },
      onEvent: (event) => {
        if (event.type !== "done" && event.type !== "message-end") return;
        finish();
        onSent();
      },
      onError: (error) => {
        finish();
        if (error instanceof StreamRefusedError && error.status === CONFLICT) setFailure("busy");
        else if (error instanceof StreamRefusedError && error.status === REFUSED) setFailure("refused");
        else setFailure("other");
        // What happened to the turn is known only from the conversation.
        onSent();
      },
    });
  }

  const blocked = waiting !== null || sending;

  function stop() {
    cancelChat(conversation.id)
      .catch(() => setFailure("other"))
      .finally(onSent);
  }

  return (
    <div className="flex flex-col gap-2">
      {failure && (
        <p role="alert" className="text-sm text-aurum-err-fg">
          {t(failure)}
        </p>
      )}
      <div className="flex items-end gap-2">
        <textarea
          value={text}
          rows={1}
          disabled={waiting !== null}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          aria-label={t("message")}
          placeholder={t("placeholder")}
          className="max-h-48 min-h-10 flex-1 resize-none rounded-input border border-aurum-border bg-aurum-bg px-3 py-2 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
        />
        {ownTurn ? (
          <button
            type="button"
            onClick={stop}
            aria-label={t("stop")}
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-aurum-accent text-white focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
          >
            <Square className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="button"
            onClick={send}
            disabled={blocked || text.trim() === ""}
            aria-label={t("send")}
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-aurum-accent text-white focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-50"
          >
            {sending ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        )}
      </div>
      <p className="text-xs text-aurum-text-3">{waiting === null ? t("settings") : waiting}</p>
    </div>
  );
}
