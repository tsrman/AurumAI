"use client";

import { useState } from "react";
import { FolderInput, Pencil, Trash2 } from "lucide-react";
import { ActionMenu } from "@/components/primitives/ActionMenu";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { useTranslations } from "next-intl";
import { MoveConversationDialog } from "../folders/MoveConversationDialog";

export interface ConversationActionsMenuProps {
  conversationTitle: string;
  isDeleting: boolean;
  onRename: () => void;
  onDelete: () => void;
  /** Offers "Move to folder" for this conversation. */
  move?: { conversationId: string; folderId: string | null };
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
  triggerClassName,
  menuWidthPx,
}: ConversationActionsMenuProps) {
  const t = useTranslations("history.actions");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);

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
