import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConversationActionsMenu } from "@/components/aurum/history/ConversationActionsMenu";
import * as foldersApi from "@/lib/folders-api";

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: true, user: { userId: "u1" }, hasCapability: () => false }),
}));

function openDialog(folderId: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ConversationActionsMenu
        conversationTitle="Plan"
        isDeleting={false}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        move={{ conversationId: "c1", folderId }}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole("button", { name: "Actions" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Move to folder" }));
  return screen.getByRole("dialog");
}

describe("moving a conversation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(foldersApi, "listFolders").mockResolvedValue([
      { id: "reports", name: "Reports", parentId: "work", conversationCount: 0 },
      { id: "work", name: "Work", parentId: null, conversationCount: 1 },
    ]);
  });

  it("lists the folders by level and marks where the conversation is", async () => {
    const dialog = openDialog("work");

    await within(dialog).findByRole("button", { name: "Reports" });

    expect(within(dialog).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "No folder",
      "Workcurrent",
      "Reports",
      "Cancel",
    ]);
    expect(within(dialog).getByRole("button", { name: /Work/ })).toBeDisabled();
  });

  it("files the conversation and closes", async () => {
    const file = vi.spyOn(foldersApi, "fileConversation").mockResolvedValue({} as never);
    const dialog = openDialog(null);

    fireEvent.click(await within(dialog).findByRole("button", { name: "Reports" }));

    await waitFor(() => expect(file).toHaveBeenCalledWith("c1", "reports"));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("stays open and says why when the move fails", async () => {
    vi.spyOn(foldersApi, "fileConversation").mockRejectedValue(new TypeError("offline"));
    const dialog = openDialog(null);

    fireEvent.click(await within(dialog).findByRole("button", { name: "Reports" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Network error");
  });

  it("closes on Escape", async () => {
    openDialog(null);

    fireEvent.keyDown(document, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
