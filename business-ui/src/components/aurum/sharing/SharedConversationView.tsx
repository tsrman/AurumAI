"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Copy, Loader2, Users } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { useAppShell } from "@/hooks/useAppShell";
import { useHistory } from "@/hooks/useHistory";
import { useSharedConversation } from "@/hooks/useSharedConversation";
import { useTurnAnswering } from "@/hooks/useTurnAnswering";
import { useAuth } from "@/providers/AuthProvider";
import { useErrorMessage } from "@/lib/errors";
import { copyConversation, copyTitle } from "@/lib/sharing-api";
import { ReadOnlyConversationProvider } from "../chat/ConversationViewContext";
import { MessageList } from "../chat/MessageList";
import { SourceDrawer } from "../chat/SourceDrawer";
import { ParticipantComposer } from "./ParticipantComposer";

function Notice({ text, alert = false }: { text: string; alert?: boolean }) {
  const t = useTranslations("sharing.view");
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
      <p role={alert ? "alert" : "status"} className="text-aurum-text-2">
        {text}
      </p>
      <Link href="/shared" className="text-sm font-medium text-aurum-accent hover:underline">
        {t("back")}
      </Link>
    </div>
  );
}

export function SharedConversationView({ conversationId }: { conversationId: string }) {
  const t = useTranslations("sharing.view");
  const tHistory = useTranslations("history");
  const tSpace = useTranslations("spaces");
  const errorMessage = useErrorMessage();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { openConversation } = useHistory();
  const { setDrawerSource } = useAppShell();
  const { data, questions, hasActiveTurn, activeTurn, answer, refresh, accessEnded, error } =
    useSharedConversation(conversationId);
  const answering = useTurnAnswering(activeTurn);
  const me = useAuth().user?.userId;
  const [replaced, setReplaced] = useState<{ id: string; model: string; was: string } | null>(null);
  // A second click lands before the button has been disabled.
  const copying = useRef(false);

  useEffect(() => () => setDrawerSource(null), [setDrawerSource]);

  // One's own conversation belongs in the chat.
  const own = data?.conversation.access === "owner";
  useEffect(() => {
    if (own) router.replace("/history");
  }, [own, router]);

  const copy = useMutation({
    mutationFn: (title: string) => copyConversation(conversationId, title),
    onSuccess: async (made) => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      if (made.replacedModel) setReplaced({ id: made.id, model: made.model, was: made.replacedModel });
      else openConversation(made.id);
    },
    onSettled: () => {
      copying.current = false;
    },
  });

  if (accessEnded) return <Notice text={t("ended")} />;
  if (error) return <Notice text={errorMessage(error)} alert />;
  if (!data || own) {
    return (
      <div role="status" className="flex flex-1 items-center justify-center text-aurum-text-3">
        <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
        {t("loading")}
      </div>
    );
  }

  const { conversation, messages } = data;
  const title = conversation.title || tHistory("newConversation");
  const participant = conversation.access === "participant";
  const sender = activeTurn?.actor;
  // A turn without a known sender is still a turn that someone is waiting for.
  const waiting = !hasActiveTurn
    ? null
    : sender?.id === me
      ? t("answeringYou")
      : sender
        ? t("answeringTo", { name: sender.name })
        : t("answering");

  function continueInCopy() {
    if (copying.current) return;
    copying.current = true;
    copy.mutate(copyTitle(conversation.title, tHistory("newConversation"), (name) => t("copyTitle", { title: name })));
  }

  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="flex items-center gap-3 border-b border-aurum-border-soft bg-aurum-surface px-6 py-4">
        <Link href="/shared" aria-label={t("back")} className="text-aurum-text-3 hover:text-aurum-text">
          <ArrowLeft className="h-5 w-5" aria-hidden="true" />
        </Link>
        <div className="min-w-0">
          <h1 className="truncate text-base font-semibold text-aurum-text">{title}</h1>
          <p className="text-sm text-aurum-text-3">
            {t(participant ? "byWriting" : "by", { name: conversation.owner?.name ?? "" })}
          </p>
          {conversation.space && (
            <Link
              href={`/spaces/${conversation.space.id}`}
              className="mt-1 inline-flex items-center gap-1.5 text-xs text-aurum-accent hover:underline focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
            >
              <Users className="h-3.5 w-3.5" aria-hidden="true" />
              {tSpace("chip", { name: conversation.space.name })}
            </Link>
          )}
        </div>
      </header>

      <ReadOnlyConversationProvider conversationId={conversationId}>
        {messages.length > 0 || questions.length > 0 ? (
          <MessageList
            messages={messages}
            questions={questions}
            answering={answering}
            onAnswer={answer}
          />
        ) : (
          <p className="flex-1 px-6 py-12 text-center text-aurum-text-3">{t("empty")}</p>
        )}
      </ReadOnlyConversationProvider>

      {participant && (
        <div className="border-t border-aurum-border-soft bg-aurum-surface px-6 pt-4">
          <ParticipantComposer
            conversation={conversation}
            waiting={waiting}
            ownTurn={hasActiveTurn && sender?.id === me}
            onSent={() => void refresh()}
          />
        </div>
      )}
      <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-aurum-border-soft bg-aurum-surface px-6 py-4">
        {!participant && waiting && <p className="mr-auto text-sm text-aurum-text-3">{waiting}</p>}
        {copy.error && (
          <p role="alert" className="text-sm text-aurum-err-fg">
            {errorMessage(copy.error)}
          </p>
        )}
        {replaced ? (
          <>
            <p role="status" className="text-sm text-aurum-text-2">
              {t("modelReplaced", { was: replaced.was, model: replaced.model })}
            </p>
            <Button type="button" onClick={() => openConversation(replaced.id)}>
              {t("openCopy")}
            </Button>
          </>
        ) : (
          <Button type="button" disabled={copy.isPending} onClick={continueInCopy}>
            {copy.isPending ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <Copy className="h-4 w-4" aria-hidden="true" />
            )}
            {t("continue")}
          </Button>
        )}
      </footer>
      <SourceDrawer />
    </div>
  );
}
