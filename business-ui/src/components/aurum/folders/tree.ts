import type { ConversationFolder } from "@/lib/folders-api";

export interface FolderChoice {
  id: string | null;
  label: string;
  depth: 0 | 1;
}

export function childrenOf(folders: ConversationFolder[], parentId: string | null) {
  return folders.filter((folder) => folder.parentId === parentId);
}

/** Every folder, each top-level one followed by its subfolders. */
export function folderChoices(folders: ConversationFolder[]): FolderChoice[] {
  return childrenOf(folders, null).flatMap((top) => [
    { id: top.id, label: top.name, depth: 0 as const },
    ...childrenOf(folders, top.id).map((sub) => ({ id: sub.id, label: sub.name, depth: 1 as const })),
  ]);
}

/** Where a folder may move: two levels at most, so one with subfolders stays at the top. */
export function parentChoices(
  folders: ConversationFolder[],
  moving: ConversationFolder,
  topLabel: string
): FolderChoice[] {
  const top: FolderChoice = { id: null, label: topLabel, depth: 0 };
  if (childrenOf(folders, moving.id).length > 0) return [top];
  return [
    top,
    ...childrenOf(folders, null)
      .filter((folder) => folder.id !== moving.id)
      .map((folder) => ({ id: folder.id, label: folder.name, depth: 0 as const })),
  ];
}
