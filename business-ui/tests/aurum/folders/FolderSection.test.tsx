import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FolderSection } from "@/components/aurum/folders/FolderSection";
import { CONVERSATION_DRAG_TYPE } from "@/components/aurum/folders/drag";
import * as foldersApi from "@/lib/folders-api";
import { LocalizedError } from "@/lib/errors";
import { useHistory } from "@/hooks/useHistory";

vi.mock("@/hooks/useHistory");
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: true, user: { userId: "u1" }, hasCapability: () => false }),
}));

const work = { id: "work", name: "Work", parentId: null, conversationCount: 1 };
const reports = { id: "reports", name: "Reports", parentId: "work", conversationCount: 0 };
const home = { id: "home", name: "Home", parentId: null, conversationCount: 0 };

const openConversation = vi.fn();

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FolderSection
        onOpen={openConversation}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        isRenaming={false}
        isDeleting={false}
      />
    </QueryClientProvider>
  );
}

const expand = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name: `Expand folder ${name}` }));
const menu = async (folder: string, item: string) => {
  fireEvent.click(await screen.findByRole("button", { name: `Folder actions: ${folder}` }));
  fireEvent.click(screen.getByRole("menuitem", { name: item }));
};
const submit = (value: string) => {
  const input = screen.getByRole("textbox", { name: "Folder name" });
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
};
const drag = (data: Record<string, string>) => ({
  dataTransfer: { types: Object.keys(data), getData: (type: string) => data[type] ?? "" },
});

describe("FolderSection", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.restoreAllMocks();
    localStorage.clear();
    vi.spyOn(foldersApi, "listFolders").mockResolvedValue([home, reports, work]);
    vi.mocked(useHistory).mockImplementation(
      (options) =>
        ({
          historyItems:
            options?.folder === "work"
              ? [{ date: "Today", conversations: [{ id: "c1", title: "Plan", time: "10:00", folderId: "work" }] }]
              : [],
          isLoading: false,
          isError: false,
          hasNextPage: false,
          fetchNextPage: vi.fn(),
        }) as unknown as ReturnType<typeof useHistory>
    );
  });

  it("shows subfolders and conversations only once a folder is expanded", async () => {
    renderSection();

    expect(await screen.findByText("Work")).toBeInTheDocument();
    expect(screen.queryByText("Reports")).not.toBeInTheDocument();
    expect(useHistory).not.toHaveBeenCalled();

    await expand("Work");

    expect(screen.getByText("Reports")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open conversation Plan" }));
    expect(openConversation).toHaveBeenCalledWith("c1");
    expect(useHistory).toHaveBeenCalledWith({ folder: "work", limit: 10 });
  });

  it("remembers which folders are open", async () => {
    const first = renderSection();
    await expand("Work");
    first.unmount();

    renderSection();

    expect(await screen.findByRole("button", { name: "Collapse folder Work" })).toBeInTheDocument();
  });

  it("creates a folder with the trimmed name", async () => {
    const create = vi.spyOn(foldersApi, "createFolder").mockResolvedValue(home);
    renderSection();

    fireEvent.click(await screen.findByRole("button", { name: "New folder" }));
    submit("  Ideas  ");

    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "Ideas", parentId: null }, expect.anything()));
    await waitFor(() => expect(screen.queryByRole("textbox")).not.toBeInTheDocument());
  });

  it("keeps the name for another try when the server refuses it", async () => {
    vi.spyOn(foldersApi, "createFolder").mockRejectedValue(new LocalizedError("folderNameTaken"));
    renderSection();

    fireEvent.click(await screen.findByRole("button", { name: "New folder" }));
    submit("Work");

    expect(await screen.findByRole("alert")).toHaveTextContent("A folder with this name already exists here");
    expect(screen.getByRole("textbox", { name: "Folder name" })).toHaveValue("Work");
  });

  it("offers a subfolder on top-level folders only", async () => {
    renderSection();
    await expand("Work");

    fireEvent.click(screen.getByRole("button", { name: "Folder actions: Reports" }));

    expect(screen.queryByRole("menuitem", { name: "New subfolder" })).not.toBeInTheDocument();
  });

  it("renames a folder", async () => {
    const update = vi.spyOn(foldersApi, "updateFolder").mockResolvedValue(home);
    renderSection();

    await menu("Home", "Rename");
    submit("House");

    await waitFor(() => expect(update).toHaveBeenCalledWith("home", { name: "House" }));
  });

  it("offers only places a folder may move to", async () => {
    const update = vi.spyOn(foldersApi, "updateFolder").mockResolvedValue(home);
    renderSection();

    await menu("Home", "Move folder");
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Top levelcurrent",
      "Work",
      "Cancel",
    ]);
    fireEvent.click(within(dialog).getByRole("button", { name: "Work" }));

    await waitFor(() => expect(update).toHaveBeenCalledWith("home", { parentId: "work" }));
  });

  it("says that conversations are kept before deleting a folder", async () => {
    const remove = vi.spyOn(foldersApi, "deleteFolder").mockResolvedValue();
    renderSection();

    await menu("Work", "Delete folder");
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("and its subfolders will be deleted. Their conversations are kept");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete folder" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith("work", expect.anything()));
  });

  it("files a conversation dropped on a folder, and ignores anything else", async () => {
    const file = vi.spyOn(foldersApi, "fileConversation").mockResolvedValue({} as never);
    renderSection();
    const target = await screen.findByTestId("folder-row-home");

    fireEvent.drop(target, drag({ "text/plain": "c9" }));
    fireEvent.drop(target, drag({ [CONVERSATION_DRAG_TYPE]: JSON.stringify({ id: "c2", folderId: "home" }) }));
    fireEvent.drop(target, drag({ [CONVERSATION_DRAG_TYPE]: JSON.stringify({ id: "c3", folderId: null }) }));

    await waitFor(() => expect(file).toHaveBeenCalledWith("c3", "home"));
    expect(file).toHaveBeenCalledTimes(1);
  });

  it("offers a retry when folders cannot be loaded", async () => {
    vi.spyOn(foldersApi, "listFolders").mockRejectedValue(new Error("down"));
    renderSection();

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load folders.");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
