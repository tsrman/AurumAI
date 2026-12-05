import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { SharedList } from "../SharedList";
import * as sharing from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "./harness";

vi.mock("@/lib/sharing-api", async (original) => ({
  ...(await original<typeof import("@/lib/sharing-api")>()),
  listSharedConversations: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

describe("SharedList", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true } as ReturnType<typeof useAuth>);
  });

  it("links to each conversation and names its owner, with no actions on it", async () => {
    vi.mocked(sharing.listSharedConversations).mockResolvedValue({
      data: [{ id: "c-1", title: "Plan", lastMessageAt: null, createdAt: "2026-12-05T09:00:00Z", owner: { id: "u", name: "Olga Owner" } }],
      pagination: { hasMore: false },
    } as unknown as Awaited<ReturnType<typeof sharing.listSharedConversations>>);
    renderWithQueries(<SharedList />);
    expect(await screen.findByRole("link", { name: /Plan/ })).toHaveAttribute("href", "/shared/c-1");
    expect(screen.getByText("Shared by Olga Owner")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("says when nothing is shared", async () => {
    vi.mocked(sharing.listSharedConversations).mockResolvedValue({ data: [], pagination: { hasMore: false } });
    renderWithQueries(<SharedList />);
    expect(await screen.findByText("Nothing has been shared with you yet.")).toBeInTheDocument();
  });
});
