"use client";

import { useState } from "react";
import { MessageSquare, Users } from "lucide-react";
import { useTranslations } from "next-intl";
import { cn } from "@/lib/utils";
import { startConversationDrag } from "./folders/drag";
import { ConversationActionsMenu } from "./history/ConversationActionsMenu";
import type { Conversation } from "@/types/aurum";

export interface SidebarConversationItemProps {
  conversation: Conversation;
  onClick: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  isRenaming: boolean;
  isDeleting: boolean;
}

export function SidebarConversationItem({
  conversation,
  onClick,
  onRename,
  onDelete,
  isRenaming,
  isDeleting,
}: SidebarConversationItemProps) {
  const t = useTranslations("sidebar");
  const [isEditing, setIsEditing] = useState(false);
  const [editTitle, setEditTitle] = useState(conversation.title);
  const folderId = conversation.folderId ?? null;

  function startRename() {
    setEditTitle(conversation.title);
    setIsEditing(true);
  }

  function saveRename() {
    const trimmed = editTitle.trim();
    if (!trimmed) {
      setEditTitle(conversation.title);
      setIsEditing(false);
      return;
    }
    if (trimmed !== conversation.title) {
      onRename(conversation.id, trimmed);
    }
    setIsEditing(false);
  }

  function cancelRename() {
    setEditTitle(conversation.title);
    setIsEditing(false);
  }

  function handleInputKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
      saveRename();
    } else if (e.key === "Escape") {
      e.preventDefault();
      cancelRename();
    }
  }

  return (
    // The wrapper is draggable, not the button: browsers differ on dragging buttons.
    <div
      className="group relative flex w-full items-center"
      draggable={!isEditing}
      onDragStart={(e) => startConversationDrag(e, { id: conversation.id, folderId })}
    >
      <button
        type="button"
        onClick={onClick}
        disabled={isDeleting || isEditing}
        aria-label={t("openConversation", { title: conversation.title })}
        className={cn(
          "flex w-full items-center gap-2 rounded-lg py-2 pl-3 pr-8 text-sm transition",
          "text-aurum-text-2 hover:bg-aurum-surface-3 hover:text-aurum-text",
          "disabled:cursor-not-allowed disabled:opacity-60"
        )}
      >
        <MessageSquare className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
        {isEditing ? (
          <span className="min-w-0 flex-1" onClick={(e) => e.stopPropagation()}>
            <input
              type="text"
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              onBlur={saveRename}
              onKeyDown={handleInputKeyDown}
              disabled={isRenaming}
              autoFocus
              aria-label={t("conversationTitle")}
              className={cn(
                "w-full rounded border border-aurum-border bg-aurum-bg px-2 py-1 text-sm text-aurum-text",
                "focus:outline-none focus:ring-2 focus:ring-aurum-accent/50",
                isRenaming && "opacity-60"
              )}
              onClick={(e) => e.stopPropagation()}
            />
          </span>
        ) : (
          <>
            <span className="truncate">{conversation.title}</span>
            {conversation.shared && (
              <Users className="h-3.5 w-3.5 shrink-0 text-aurum-text-3" role="img" aria-label={t("shared")} />
            )}
            <span className="ml-auto shrink-0 text-xs text-aurum-text-3">
              {conversation.time}
            </span>
          </>
        )}
      </button>

      {!isEditing && (
        <div className="absolute right-1 top-1/2 -translate-y-1/2">
          <ConversationActionsMenu
            conversationTitle={conversation.title}
            isDeleting={isDeleting}
            onRename={startRename}
            onDelete={() => onDelete(conversation.id)}
            move={{ conversationId: conversation.id, folderId }}
            share={{ conversationId: conversation.id, shared: conversation.shared ?? false }}
            space={{ conversationId: conversation.id, space: conversation.space ?? null }}
          />
        </div>
      )}
    </div>
  );
}
