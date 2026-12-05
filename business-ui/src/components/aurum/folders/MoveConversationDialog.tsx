"use client";

import { useTranslations } from "next-intl";
import { useFolderActions, useFolders } from "@/hooks/useFolders";
import { useErrorMessage } from "@/lib/errors";
import { FolderPickerDialog } from "./FolderPickerDialog";
import { folderChoices } from "./tree";

export function MoveConversationDialog({
  conversationId,
  folderId,
  onClose,
}: {
  conversationId: string;
  folderId: string | null;
  onClose: () => void;
}) {
  const t = useTranslations("folders");
  const errorMessage = useErrorMessage();
  const folders = useFolders();
  const { file } = useFolderActions();
  const failure = file.error ?? folders.error;

  return (
    <FolderPickerDialog
      title={t("pickFolder")}
      choices={[{ id: null, label: t("none"), depth: 0 }, ...folderChoices(folders.data ?? [])]}
      currentId={folderId}
      busy={file.isPending}
      error={failure ? errorMessage(failure) : null}
      onPick={(target) => file.mutate({ conversationId, folderId: target }, { onSuccess: onClose })}
      onCancel={onClose}
    />
  );
}
