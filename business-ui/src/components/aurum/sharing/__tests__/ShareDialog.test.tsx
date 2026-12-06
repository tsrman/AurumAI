import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { ShareDialog } from "../ShareDialog";
import * as api from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "./harness";

vi.mock("@/lib/sharing-api", async (original) => ({
  ...(await original<typeof import("@/lib/sharing-api")>()),
  listShares: vi.fn(),
  replaceShares: vi.fn(),
  removeShare: vi.fn(),
  searchRecipients: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

const friend = { id: "u-friend", name: "Friend", email: "friend@example.com" };
const analysts = { id: "g-1", name: "Analysts" };
const existing: api.ConversationShare = { id: "s-1", role: "viewer", user: friend, group: null, createdAt: "2026-12-05T10:00:00Z" };

function allowSharing(allowed: boolean) {
  vi.mocked(useAuth).mockReturnValue({
    hasCapability: (key: string) => allowed && key === "conversations.share",
  } as unknown as ReturnType<typeof useAuth>);
}

const open = () => renderWithQueries(<ShareDialog conversationId="c-1" onClose={vi.fn()} />);

describe("ShareDialog", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    allowSharing(true);
    vi.mocked(api.listShares).mockResolvedValue([existing]);
    vi.mocked(api.replaceShares).mockResolvedValue([existing]);
    vi.mocked(api.removeShare).mockResolvedValue(undefined);
    vi.mocked(api.searchRecipients).mockResolvedValue({ users: [friend], groups: [analysts] });
  });

  it("says what a recipient will see and that copies stay", async () => {
    open();
    expect(await screen.findByText(/see everything in this conversation/i)).toHaveTextContent(/later messages/i);
    expect(screen.getByText(/see everything in this conversation/i)).toHaveTextContent(/your permissions/i);
    expect(screen.getByText(/see everything in this conversation/i)).toHaveTextContent(/copies they have made stay/i);
  });

  it("adds a found group to the whole current set", async () => {
    open();
    await screen.findByText("Friend");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "an" } });
    // Someone who already has access is not offered again.
    fireEvent.click(await screen.findByRole("button", { name: "Share with Analysts" }));
    expect(screen.queryByRole("button", { name: "Share with Friend" })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(api.replaceShares).toHaveBeenCalledWith("c-1", {
        userIds: ["u-friend"],
        groupIds: ["g-1"],
        participantUserIds: [],
        participantGroupIds: [],
      })
    );
    // The search is done with: left in place, it would read "No one found".
    await waitFor(() => expect(screen.getByRole("searchbox")).toHaveValue(""));
  });

  it("says that a participant sends messages that are answered with their own access", async () => {
    open();
    expect(await screen.findByText(/see everything in this conversation/i)).toHaveTextContent(/participants/i);
    expect(screen.getByText(/see everything in this conversation/i)).toHaveTextContent(/only what everyone here can use/i);
  });

  it("shows each recipient's role and raises one to participant over the whole set", async () => {
    vi.mocked(api.listShares).mockResolvedValue([
      existing,
      { id: "s-2", role: "viewer", user: null, group: analysts, createdAt: "2026-12-05T10:00:00Z" },
    ]);
    open();
    const role = await screen.findByRole("combobox", { name: "Role of Friend" });
    expect(role).toHaveValue("viewer");
    fireEvent.change(role, { target: { value: "participant" } });
    await waitFor(() =>
      expect(api.replaceShares).toHaveBeenCalledWith("c-1", {
        userIds: [],
        groupIds: ["g-1"],
        participantUserIds: ["u-friend"],
        participantGroupIds: [],
      })
    );
  });

  it("keeps a participant a participant when someone else is added", async () => {
    vi.mocked(api.listShares).mockResolvedValue([{ ...existing, role: "participant" }]);
    open();
    expect(await screen.findByRole("combobox", { name: "Role of Friend" })).toHaveValue("participant");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "an" } });
    fireEvent.click(await screen.findByRole("button", { name: "Share with Analysts" }));
    await waitFor(() =>
      expect(api.replaceShares).toHaveBeenCalledWith("c-1", {
        userIds: [],
        groupIds: ["g-1"],
        participantUserIds: ["u-friend"],
        participantGroupIds: [],
      })
    );
  });

  it("lets a role be lowered but not raised without the right to share", async () => {
    allowSharing(false);
    vi.mocked(api.listShares).mockResolvedValue([
      { ...existing, role: "participant" },
      { id: "s-2", role: "viewer", user: null, group: analysts, createdAt: "2026-12-05T10:00:00Z" },
    ]);
    open();
    expect(await screen.findByRole("combobox", { name: "Role of Analysts" })).toBeDisabled();
    const lowered = screen.getByRole("combobox", { name: "Role of Friend" });
    expect(lowered).toBeEnabled();
    fireEvent.change(lowered, { target: { value: "viewer" } });
    await waitFor(() =>
      expect(api.replaceShares).toHaveBeenCalledWith("c-1", {
        userIds: ["u-friend"],
        groupIds: ["g-1"],
        participantUserIds: [],
        participantGroupIds: [],
      })
    );
  });

  it("does not search for a single character", async () => {
    open();
    await screen.findByText("Friend");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "a" } });
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(api.searchRecipients).not.toHaveBeenCalled();
  });

  it("lets access be removed without the right to share", async () => {
    allowSharing(false);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Remove access for Friend" }));
    await waitFor(() => expect(api.removeShare).toHaveBeenCalledWith("c-1", "s-1"));
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
  });
});
