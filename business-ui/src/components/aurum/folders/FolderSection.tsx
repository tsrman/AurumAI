"use client";

import { useState } from "react";
import { ChevronRight, Folder, FolderInput, FolderPlus, Loader2, Pencil, Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { ActionMenu, type ActionMenuItem } from "@/components/primitives/ActionMenu";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { useFolderActions, useFolders } from "@/hooks/useFolders";
import { useHistory } from "@/hooks/useHistory";
import { useErrorMessage } from "@/lib/errors";
import type { ConversationFolder } from "@/lib/folders-api";
import { cn } from "@/lib/utils";
import { useAuth } from "@/providers/AuthProvider";
import { SidebarConversationItem } from "../SidebarConversationItem";
import { conversationDropTarget } from "./drag";
import { FolderNameInput } from "./FolderNameInput";
import { FolderPickerDialog } from "./FolderPickerDialog";
import { childrenOf, parentChoices } from "./tree";
import { useOpenFolders } from "./useOpenFolders";

export interface ConversationHandlers {
  onOpen: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  isRenaming: boolean;
  isDeleting: boolean;
}

/** The conversations of one expanded folder; nothing is loaded for a collapsed one. */
function FolderConversations({
  folderId,
  hasSubfolders,
  handlers,
}: {
  folderId: string;
  hasSubfolders: boolean;
  handlers: ConversationHandlers;
}) {
  const t = useTranslations("folders");
  const { historyItems, isLoading, isError, hasNextPage, fetchNextPage, refetch } = useHistory({
    folder: folderId,
    limit: 10,
  });
  const conversations = historyItems.flatMap((group) => group.conversations);

  if (isLoading && conversations.length === 0) {
    return (
      <div role="status" className="px-3 py-1 text-xs text-aurum-text-3">
        {t("loading")}
      </div>
    );
  }
  if (isError && conversations.length === 0) {
    return (
      <button type="button" onClick={() => refetch()} className="px-3 py-1 text-left text-xs underline">
        {t("retry")}
      </button>
    );
  }

  return (
    <>
      {conversations.map((conversation) => (
        <SidebarConversationItem
          key={conversation.id}
          conversation={conversation}
          onClick={() => handlers.onOpen(conversation.id)}
          onRename={handlers.onRename}
          onDelete={handlers.onDelete}
          isRenaming={handlers.isRenaming}
          isDeleting={handlers.isDeleting}
        />
      ))}
      {conversations.length === 0 && !hasSubfolders && (
        <div className="px-3 py-1 text-xs text-aurum-text-3">{t("emptyFolder")}</div>
      )}
      {hasNextPage && (
        <button
          type="button"
          onClick={() => fetchNextPage()}
          className="px-3 py-1 text-left text-xs text-aurum-text-3 underline"
        >
          {t("showMore")}
        </button>
      )}
    </>
  );
}

export function FolderSection(handlers: ConversationHandlers) {
  const t = useTranslations("folders");
  const errorMessage = useErrorMessage();
  const { user } = useAuth();
  const folders = useFolders();
  const { create, update, remove, file } = useFolderActions();
  const { isOpen, setOpen } = useOpenFolders(user?.userId ?? "");
  // Where a new folder is being named: null is the top level, undefined nowhere.
  const [addingTo, setAddingTo] = useState<string | null | undefined>(undefined);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [moving, setMoving] = useState<ConversationFolder | null>(null);
  const [deleting, setDeleting] = useState<ConversationFolder | null>(null);
  const all = folders.data ?? [];
  const failure = create.error ?? update.error ?? remove.error ?? file.error;

  const clearFailures = () => {
    create.reset();
    update.reset();
    remove.reset();
    file.reset();
  };

  const startAdding = (parentId: string | null) => {
    clearFailures();
    if (parentId !== null) setOpen(parentId, true);
    setAddingTo(parentId);
  };

  const newFolder = (parentId: string | null) =>
    addingTo === parentId && (
      <div className="flex items-center gap-2 py-1 pl-3">
        <Folder className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
        <FolderNameInput
          onSubmit={(name) => create.mutateAsync({ name, parentId })}
          onDone={() => setAddingTo(undefined)}
        />
      </div>
    );

  const renderFolder = (folder: ConversationFolder) => {
    const open = isOpen(folder.id);
    const subfolders = childrenOf(all, folder.id);
    const items: ActionMenuItem[] = [
      ...(folder.parentId === null
        ? [
            {
              key: "sub",
              label: t("addSubfolder"),
              icon: <FolderPlus className="h-4 w-4" aria-hidden="true" />,
              onSelect: () => startAdding(folder.id),
            },
          ]
        : []),
      {
        key: "rename",
        label: t("rename"),
        icon: <Pencil className="h-4 w-4" aria-hidden="true" />,
        onSelect: () => {
          clearFailures();
          setRenaming(folder.id);
        },
      },
      {
        key: "move",
        label: t("move"),
        icon: <FolderInput className="h-4 w-4" aria-hidden="true" />,
        onSelect: () => {
          clearFailures();
          setMoving(folder);
        },
      },
      {
        key: "delete",
        label: t("delete"),
        icon: <Trash2 className="h-4 w-4" aria-hidden="true" />,
        danger: true,
        onSelect: () => {
          clearFailures();
          setDeleting(folder);
        },
      },
    ];

    return (
      <li key={folder.id}>
        <div
          data-testid={`folder-row-${folder.id}`}
          className="group relative flex items-center"
          {...conversationDropTarget(folder.id, (conversationId, folderId) => {
            clearFailures();
            file.mutate({ conversationId, folderId });
          })}
        >
          {renaming === folder.id ? (
            <div className="flex w-full items-center gap-2 py-1 pl-3">
              <Folder className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
              <FolderNameInput
                initial={folder.name}
                onSubmit={(name) => update.mutateAsync({ id: folder.id, name })}
                onDone={() => setRenaming(null)}
              />
            </div>
          ) : (
            <>
              <button
                type="button"
                onClick={() => setOpen(folder.id, !open)}
                aria-expanded={open}
                aria-label={t(open ? "collapse" : "expand", { name: folder.name })}
                className="flex w-full items-center gap-2 rounded-lg py-2 pl-1 pr-8 text-sm text-aurum-text-2 transition hover:bg-aurum-surface-3 hover:text-aurum-text"
              >
                <ChevronRight
                  className={cn("h-3.5 w-3.5 shrink-0 transition-transform", open && "rotate-90")}
                  aria-hidden="true"
                />
                <Folder className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
                <span className="truncate">{folder.name}</span>
                {folder.conversationCount > 0 && (
                  <span
                    className="ml-auto shrink-0 text-xs text-aurum-text-3"
                    title={t("count", { count: folder.conversationCount })}
                  >
                    {folder.conversationCount}
                  </span>
                )}
              </button>
              <div className="absolute right-1 top-1/2 -translate-y-1/2">
                <ActionMenu
                  triggerLabel={t("menu", { name: folder.name })}
                  menuLabel={t("menu", { name: folder.name })}
                  items={items}
                />
              </div>
            </>
          )}
        </div>
        {open && (
          <div className="flex flex-col pl-4">
            {(subfolders.length > 0 || addingTo === folder.id) && (
              <ul>{subfolders.map(renderFolder)}</ul>
            )}
            {newFolder(folder.id)}
            <FolderConversations
              folderId={folder.id}
              hasSubfolders={subfolders.length > 0}
              handlers={handlers}
            />
          </div>
        )}
      </li>
    );
  };

  return (
    <div className="mb-3 flex flex-col gap-1">
      <div className="flex items-center justify-between px-3">
        <span className="text-xs font-bold tracking-wider text-aurum-text-3">{t("title")}</span>
        <button
          type="button"
          onClick={() => startAdding(null)}
          aria-label={t("add")}
          title={t("add")}
          className="rounded p-1 text-aurum-text-3 hover:bg-aurum-surface-3 hover:text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
        >
          <FolderPlus className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {folders.isLoading && (
        <div role="status" className="flex items-center gap-2 px-3 py-1 text-xs text-aurum-text-3">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          {t("loading")}
        </div>
      )}
      {folders.isError && (
        <div role="alert" className="px-3 py-1 text-xs text-aurum-err-fg">
          {t("loadFailed")}{" "}
          <button type="button" onClick={() => void folders.refetch()} className="underline">
            {t("retry")}
          </button>
        </div>
      )}
      {failure && !moving && (
        <div role="alert" className="px-3 py-1 text-xs text-aurum-err-fg">
          {errorMessage(failure)}
        </div>
      )}

      <ul>{childrenOf(all, null).map(renderFolder)}</ul>
      {newFolder(null)}

      {moving && (
        <FolderPickerDialog
          title={t("move")}
          choices={parentChoices(all, moving, t("topLevel"))}
          currentId={moving.parentId}
          busy={update.isPending}
          error={update.error ? errorMessage(update.error) : null}
          onPick={(parentId) =>
            update.mutate({ id: moving.id, parentId }, { onSuccess: () => setMoving(null) })
          }
          onCancel={() => setMoving(null)}
        />
      )}
      <ConfirmDialog
        open={deleting !== null}
        title={t("deleteTitle")}
        description={
          deleting
            ? t(childrenOf(all, deleting.id).length > 0 ? "deleteWithSubfolders" : "deleteDescription", {
                name: deleting.name,
              })
            : undefined
        }
        confirmLabel={t("delete")}
        cancelLabel={t("cancel")}
        destructive
        onConfirm={() => {
          if (deleting) remove.mutate(deleting.id);
          setDeleting(null);
        }}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
