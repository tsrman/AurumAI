"use client";

import Link from "next/link";
import { Users } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Badge } from "@/components/primitives/Badge";
import { Pill } from "@/components/primitives/Pill";
import { useAppShell } from "@/hooks/useAppShell";
import { getConversationHead } from "@/lib/sharing-api";
import { useTranslations } from "next-intl";

/** The space the open conversation is in. It reads the same request that follows a shared
 * conversation, under the same key, so the request is made once. */
function SpaceChip({ conversationId }: { conversationId: string }) {
  const t = useTranslations("spaces");
  const head = useQuery({
    queryKey: ["conversations", "head", conversationId],
    queryFn: () => getConversationHead(conversationId),
    retry: false,
    gcTime: 0,
  });
  const space = head.data?.space;
  if (!space) return null;
  return (
    <Link
      href={`/spaces/${space.id}`}
      className="mt-1 inline-flex items-center gap-1.5 text-xs text-aurum-accent hover:underline focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
    >
      <Users className="h-3.5 w-3.5" aria-hidden="true" />
      {t("chip", { name: space.name })}
    </Link>
  );
}

export function ChatHeader() {
  const t = useTranslations("chat.header");
  const { agents, activeAgentId, activeConversationId, setActiveConversationId } = useAppShell();
  const active = agents.find((a) => a.id === activeAgentId);

  return (
    <header className="flex items-center justify-between border-b border-aurum-border-soft bg-aurum-surface px-6 py-4">
      <div className="flex items-center gap-3">
        {active && <Badge color={active.badgeColor}>{active.badge}</Badge>}
        <div>
          <h1 className="text-base font-semibold text-aurum-text">
            {active?.name ?? t("fallbackTitle")}
          </h1>
          <p className="text-sm text-aurum-text-3">{active?.kindLabel}</p>
          {activeConversationId && <SpaceChip conversationId={activeConversationId} />}
        </div>
      </div>
      <Pill onClick={() => setActiveConversationId(null)}>{t("newChat")}</Pill>
    </header>
  );
}
