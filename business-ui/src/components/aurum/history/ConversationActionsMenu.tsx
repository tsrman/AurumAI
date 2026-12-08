"use client";

import { useState } from "react";
import { FolderInput, Pencil, Share2, Trash2, Users } from "lucide-react";
import { ActionMenu } from "@/components/primitives/ActionMenu";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { useTranslations } from "next-intl";
import { useAuth } from "@/providers/AuthProvider";
import { MoveConversationDialog } from "../folders/MoveConversationDialog";
import { ShareDialog } from "../sharing/ShareDialog";
import { AddToSpaceDialog } from "../spaces/AddToSpaceDialog";

export interface ConversationActionsMenuProps {
  conversationTitle: string;
  isDeleting: boolean;
  onRename: () => void;
  onDelete: () => void;
  /** Offers "Move to folder" for this conversation. */
  move?: { conversationId: string; folderId: string | null };
  /** Offers "Share" for this conversation: to those who may share, and wherever there
   * is access that can be taken away. */
  share?: { conversationId: string; shared: boolean };
  /** Offers "Add to space" for this conversation: to those who may share, and wherever it is
   * already in a space, so that it can be taken out. */
  space?: { conversationId: string; space: { id: string; name: string } | null };
  /** Extra classes for the 3-dot trigger button (e.g. positioning). */
  triggerClassName?: string;
  menuWidthPx?: number;
}

/** The actions of a conversation, shared by history cards and the sidebar. Deletion uses
 * ConfirmDialog rather than native window.confirm.
 */
export function ConversationActionsMenu({
  conversationTitle,
  isDeleting,
  onRename,
  onDelete,
  move,
  share,
  space,
  triggerClassName,
  menuWidthPx,
}: ConversationActionsMenuProps) {
  const t = useTranslations("history.actions");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [spaceOpen, setSpaceOpen] = useState(false);
  const mayShare = useAuth().hasCapability("conversations.share");
  const tSpace = useTranslations("spaces.add");

  return (
    <>
      <ActionMenu
        triggerLabel={t("trigger")}
        menuLabel={t("menu")}
        busy={isDeleting}
        triggerClassName={triggerClassName}
        menuWidthPx={menuWidthPx}
        items={[
          {
            key: "rename",
            label: t("rename"),
            icon: <Pencil className="h-4 w-4" aria-hidden="true" />,
            onSelect: onRename,
          },
          ...(share && (mayShare || share.shared)
            ? [
                {
                  key: "share",
                  label: t("share"),
                  icon: <Share2 className="h-4 w-4" aria-hidden="true" />,
                  onSelect: () => setShareOpen(true),
                },
              ]
            : []),
          ...(space && (mayShare || space.space)
            ? [
                {
                  key: "space",
                  label: space.space ? tSpace("menuIn", { name: space.space.name }) : tSpace("menu"),
                  icon: <Users className="h-4 w-4" aria-hidden="true" />,
                  onSelect: () => setSpaceOpen(true),
                },
              ]
            : []),
          ...(move
            ? [
                {
                  key: "move",
                  label: t("move"),
                  icon: <FolderInput className="h-4 w-4" aria-hidden="true" />,
                  onSelect: () => setMoveOpen(true),
                },
              ]
            : []),
          {
            key: "delete",
            label: t("delete"),
            icon: <Trash2 className="h-4 w-4" aria-hidden="true" />,
            danger: true,
            onSelect: () => setConfirmOpen(true),
          },
        ]}
      />

      {move && moveOpen && (
        <MoveConversationDialog
          conversationId={move.conversationId}
          folderId={move.folderId}
          onClose={() => setMoveOpen(false)}
        />
      )}

      {share && shareOpen && (
        <ShareDialog conversationId={share.conversationId} onClose={() => setShareOpen(false)} />
      )}

      {space && spaceOpen && (
        <AddToSpaceDialog
          conversationId={space.conversationId}
          space={space.space}
          onClose={() => setSpaceOpen(false)}
        />
      )}

      <ConfirmDialog
        open={confirmOpen}
        title={t("deleteTitle")}
        description={t("deleteDescription", { title: conversationTitle })}
        confirmLabel={t("delete")}
        cancelLabel={t("cancel")}
        destructive
        onConfirm={() => {
          setConfirmOpen(false);
          onDelete();
        }}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
