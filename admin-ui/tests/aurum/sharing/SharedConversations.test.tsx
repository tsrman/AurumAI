import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SharedConversations } from "@/components/sharing/SharedConversations";
import * as api from "@/lib/api";

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  getConversationShares: vi.fn(),
  revokeConversationShare: vi.fn(),
}));

const owner = { id: "u-1", name: "Olga Owner", email: "olga@example.com" };
const share = (id: string, over: Partial<api.AdminConversationShare>): api.AdminConversationShare => ({
  id,
  conversationId: "0a1b2c3d-0000-0000-0000-000000000000",
  owner,
  user: null,
  group: null,
  role: "viewer",
  createdAt: "2026-12-05T10:00:00Z",
  ...over,
});

function open(canWrite = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SharedConversations canWrite={canWrite} />
    </QueryClientProvider>
  );
}

describe("SharedConversations", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(api.getConversationShares).mockResolvedValue({
      data: [
        share("s-1", { user: { id: "u-2", name: "Fred Friend", email: "fred@example.com" } }),
        share("s-2", { group: { id: "g-1", name: "Analysts" }, role: "participant" }),
      ],
      pagination: { hasMore: false },
    } as unknown as Awaited<ReturnType<typeof api.getConversationShares>>);
    vi.mocked(api.revokeConversationShare).mockResolvedValue(undefined);
  });

  it("lists who shares with whom, naming a conversation only by its identifier", async () => {
    open();
    const rows = await screen.findAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent("Olga Owner");
    expect(rows[1]).toHaveTextContent("Fred Friend");
    expect(rows[1]).toHaveTextContent("0a1b2c3d");
    expect(rows[2]).toHaveTextContent("Analysts");
  });

  it("says who may only read and who may also write", async () => {
    open();
    const rows = await screen.findAllByRole("row");
    expect(within(rows[0]).getByRole("columnheader", { name: "Role" })).toBeInTheDocument();
    expect(rows[1]).toHaveTextContent("Viewer");
    expect(rows[2]).toHaveTextContent("Participant");
  });

  it("revokes only after confirmation", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke access of Analysts" }));
    expect(api.revokeConversationShare).not.toHaveBeenCalled();
    const dialog = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(api.revokeConversationShare).toHaveBeenCalledWith("s-2"));
    await waitFor(() => expect(api.getConversationShares).toHaveBeenCalledTimes(2));
  });

  it("loads further pages on request", async () => {
    vi.mocked(api.getConversationShares)
      .mockResolvedValueOnce({
        data: [share("s-1", { group: { id: "g-1", name: "Analysts" } })],
        pagination: { hasMore: true, cursor: "s-1" },
      } as never)
      .mockResolvedValueOnce({
        data: [share("s-2", { group: { id: "g-2", name: "Auditors" } })],
        pagination: { hasMore: false },
      } as never);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Auditors")).toBeInTheDocument();
    expect(api.getConversationShares).toHaveBeenLastCalledWith("s-1");
  });

  it("says when nothing is shared", async () => {
    vi.mocked(api.getConversationShares).mockResolvedValue({ data: [], pagination: { hasMore: false } } as never);
    open();
    expect(await screen.findByText("No conversation is shared.")).toBeInTheDocument();
  });
});
