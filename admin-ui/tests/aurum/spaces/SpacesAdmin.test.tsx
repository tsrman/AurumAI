import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SpacesAdmin } from "@/components/spaces/SpacesAdmin";
import * as api from "@/lib/api";

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  getAdminSpaces: vi.fn(),
  getAdminSpaceMembers: vi.fn(),
  getAdminUsers: vi.fn(),
  nameSpaceManager: vi.fn(),
  removeSpaceMember: vi.fn(),
  deleteAdminSpace: vi.fn(),
}));

const creator = { id: "u-1", name: "Olga Owner", email: "olga@example.com" };
const space = (id: string, over: Partial<api.AdminSpace>): api.AdminSpace => ({
  id,
  name: "Quarterly close",
  creator,
  memberCount: 3,
  managerCount: 1,
  conversationCount: 2,
  createdAt: "2026-12-05T10:00:00Z",
  ...over,
});

function open(canWrite = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SpacesAdmin canWrite={canWrite} />
    </QueryClientProvider>
  );
}

describe("SpacesAdmin", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(api.getAdminSpaces).mockResolvedValue({
      data: [space("s-1", {}), space("s-2", { name: "Orphan", managerCount: 0, creator: null, conversationCount: 1 })],
      pagination: { hasMore: false },
    } as unknown as Awaited<ReturnType<typeof api.getAdminSpaces>>);
    vi.mocked(api.getAdminSpaceMembers).mockResolvedValue([
      { id: "m-1", role: "viewer", user: { id: "u-2", name: "Fred Friend", email: "fred@example.com" }, group: null, createdAt: "" },
    ]);
    vi.mocked(api.getAdminUsers).mockResolvedValue({
      data: [{ id: "u-3", email: "nina@example.com", fullName: "Nina New", role: "member", status: "active" }],
    } as unknown as Awaited<ReturnType<typeof api.getAdminUsers>>);
    vi.mocked(api.nameSpaceManager).mockResolvedValue(undefined);
    vi.mocked(api.removeSpaceMember).mockResolvedValue(undefined);
    vi.mocked(api.deleteAdminSpace).mockResolvedValue(undefined);
  });

  it("lists spaces with their sizes and points at one that has no manager", async () => {
    open();
    const rows = await screen.findAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent("Quarterly close");
    expect(rows[1]).toHaveTextContent("Olga Owner");
    expect(rows[2]).toHaveTextContent("No manager");
    expect(rows[2]).toHaveTextContent("Removed user");
  });

  it("offers no action to someone who may only read", async () => {
    open(false);
    await screen.findAllByRole("row");
    expect(screen.queryByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
  });

  it("names a manager from the people found", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Members of Orphan" }));
    fireEvent.click(await screen.findByRole("button", { name: "Make Nina New a manager" }));
    await waitFor(() => expect(api.nameSpaceManager).toHaveBeenCalledWith("s-2", "u-3"));
  });

  it("removes a member", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Members of Quarterly close" }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove Fred Friend from the space" }));
    await waitFor(() => expect(api.removeSpaceMember).toHaveBeenCalledWith("s-1", "m-1"));
  });

  it("deletes a space only after the administrator confirms and says what stays", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Delete Quarterly close" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("2 conversations stay");
    expect(api.deleteAdminSpace).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(api.deleteAdminSpace).toHaveBeenCalledWith("s-1"));
  });
});
