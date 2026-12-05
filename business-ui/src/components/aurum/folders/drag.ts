import type { DragEvent } from "react";

/** A type of our own, so that dropped text, links and files do nothing. */
export const CONVERSATION_DRAG_TYPE = "application/x-aurum-conversation";

export interface DraggedConversation {
  id: string;
  folderId: string | null;
}

export function startConversationDrag(event: DragEvent, conversation: DraggedConversation) {
  event.dataTransfer.setData(CONVERSATION_DRAG_TYPE, JSON.stringify(conversation));
  event.dataTransfer.effectAllowed = "move";
}

/** Handlers that make an element accept a dragged conversation from another place. */
export function conversationDropTarget(
  folderId: string | null,
  onDrop: (conversationId: string, folderId: string | null) => void
) {
  const carries = (event: DragEvent) =>
    Array.from(event.dataTransfer.types).includes(CONVERSATION_DRAG_TYPE);
  return {
    onDragOver: (event: DragEvent) => {
      if (carries(event)) event.preventDefault();
    },
    onDrop: (event: DragEvent) => {
      if (!carries(event)) return;
      event.preventDefault();
      event.stopPropagation();
      let dragged: DraggedConversation;
      try {
        dragged = JSON.parse(event.dataTransfer.getData(CONVERSATION_DRAG_TYPE)) as DraggedConversation;
      } catch {
        return;
      }
      if (dragged.folderId !== folderId) onDrop(dragged.id, folderId);
    },
  };
}
