import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { SpaceView } from "../SpaceView";
import * as api from "@/lib/spaces-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "../../sharing/__tests__/harness";

const replace = vi.fn();
const openConversation = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, push: vi.fn() }) }));
vi.mock("@/hooks/useHistory", () => ({ useHistory: () => ({ openConversation }) }));
vi.mock("../SpaceMembersEditor", () => ({ SpaceMembersEditor: () => <div>members editor</div> }));
vi.mock("@/lib/spaces-api", async (original) => ({
  ...(await original<typeof import("@/lib/spaces-api")>()),
  getSpace: vi.fn(),
  renameSpace: vi.fn(),
  deleteSpace: vi.fn(),
  listSpaceConversations: vi.fn(),
  takeConversationOutOfSpace: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

const space = (role: api.SpaceRole): api.Space => ({
  id: "s-1",
  name: "Analytics",
  role,
  memberCount: 3,
  conversationCount: 2,
  createdAt: "2026-12-08T10:00:00Z",
});
const conversation = (id: string, title: string, access: api.SpaceConversation["access"]) =>
  ({
    id,
    title,
    lastMessageAt: null,
    createdAt: "2026-12-08T09:00:00Z",
    owner: { id: "u", name: "Olga" },
    access,
  }) as unknown as api.SpaceConversation;

function serve(role: api.SpaceRole) {
  vi.mocked(api.getSpace).mockResolvedValue(space(role));
  vi.mocked(api.listSpaceConversations).mockResolvedValue({
    data: [conversation("c-1", "Mine", "owner"), conversation("c-2", "Hers", "participant")],
    pagination: { hasMore: false },
  });
}

describe("SpaceView", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true } as ReturnType<typeof useAuth>);
    vi.mocked(api.takeConversationOutOfSpace).mockResolvedValue(undefined);
    vi.mocked(api.deleteSpace).mockResolvedValue(undefined);
    vi.mocked(api.renameSpace).mockResolvedValue(space("manager"));
  });

  it("opens one's own conversation in the chat and another's in the shared view", async () => {
    serve("participant");
    renderWithQueries(<SpaceView spaceId="s-1" />);

    expect(await screen.findByRole("link", { name: /Hers/ })).toHaveAttribute("href", "/shared/c-2");
    fireEvent.click(screen.getByRole("button", { name: /^Mine/ }));
    expect(openConversation).toHaveBeenCalledWith("c-1");
    expect(screen.getByText("members editor")).toBeInTheDocument();
  });

  it("gives a manager the rename, the deletion and a way to take out anyone's conversation", async () => {
    serve("manager");
    renderWithQueries(<SpaceView spaceId="s-1" />);

    expect(await screen.findByRole("button", { name: 'Take "Hers" out of the space' })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: 'Take "Mine" out of the space' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Name of the space" }), { target: { value: " Legal " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.renameSpace).toHaveBeenCalledWith("s-1", "Legal"));
  });

  it("leaves a participant only their own conversations to take out, and no rename or deletion", async () => {
    serve("participant");
    renderWithQueries(<SpaceView spaceId="s-1" />);

    expect(await screen.findByRole("button", { name: 'Take "Mine" out of the space' })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: 'Take "Hers" out of the space' })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Rename" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete space" })).not.toBeInTheDocument();
  });

  it("asks before deleting and goes back to the list afterwards", async () => {
    serve("manager");
    renderWithQueries(<SpaceView spaceId="s-1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Delete space" }));
    expect(screen.getByText(/will be deleted for everyone/)).toBeInTheDocument();
    expect(api.deleteSpace).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete space" }).at(-1)!);

    await waitFor(() => expect(api.deleteSpace).toHaveBeenCalledWith("s-1"));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/spaces"));
  });

  it("says a space is gone, with the way back", async () => {
    const { LocalizedError } = await import("@/lib/errors");
    vi.mocked(api.getSpace).mockRejectedValue(new LocalizedError("spaceNotFound"));
    vi.mocked(api.listSpaceConversations).mockRejectedValue(new LocalizedError("spaceNotFound"));
    renderWithQueries(<SpaceView spaceId="s-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
    expect(screen.getByRole("link", { name: "All spaces" })).toHaveAttribute("href", "/spaces");
  });
});
