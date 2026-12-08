import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { SpaceMembersEditor } from "../SpaceMembersEditor";
import * as api from "@/lib/spaces-api";
import * as sharing from "@/lib/sharing-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "../../sharing/__tests__/harness";

vi.mock("@/lib/spaces-api", async (original) => ({
  ...(await original<typeof import("@/lib/spaces-api")>()),
  listSpaceMembers: vi.fn(),
  replaceSpaceMembers: vi.fn(),
  removeSpaceMember: vi.fn(),
}));
vi.mock("@/lib/sharing-api", async (original) => ({
  ...(await original<typeof import("@/lib/sharing-api")>()),
  searchRecipients: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

const olga = { id: "u-olga", name: "Olga", email: "olga@example.com" };
const ivan = { id: "u-ivan", name: "Ivan", email: "ivan@example.com" };
const analysts = { id: "g-1", name: "Analysts" };
const member = (id: string, role: api.SpaceRole, who: Partial<api.SpaceMember>): api.SpaceMember => ({
  id,
  role,
  user: null,
  group: null,
  createdAt: "2026-12-08T10:00:00Z",
  ...who,
});
const space = (role: api.SpaceRole): api.Space => ({
  id: "s-1",
  name: "Analytics",
  role,
  memberCount: 3,
  conversationCount: 4,
  createdAt: "2026-12-08T10:00:00Z",
});

function signIn(userId: string, capabilities: string[] = ["spaces.create"]) {
  vi.mocked(useAuth).mockReturnValue({
    user: { userId },
    hasCapability: (key: string) => capabilities.includes(key),
  } as unknown as ReturnType<typeof useAuth>);
}

describe("SpaceMembersEditor", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    signIn("u-olga");
    vi.mocked(api.listSpaceMembers).mockResolvedValue([
      member("m-1", "manager", { user: olga }),
      member("m-2", "participant", { group: analysts }),
    ]);
    vi.mocked(api.replaceSpaceMembers).mockResolvedValue([]);
    vi.mocked(api.removeSpaceMember).mockResolvedValue(undefined);
    vi.mocked(sharing.searchRecipients).mockResolvedValue({ users: [ivan], groups: [] });
  });

  it("tells a manager that everyone reads everything, and how many conversations a new member touches", async () => {
    renderWithQueries(<SpaceMembersEditor space={space("manager")} />);

    expect(await screen.findByText(/reads every conversation in this space/)).toHaveTextContent("4 conversations are");
  });

  it("never offers a group the manager role", async () => {
    renderWithQueries(<SpaceMembersEditor space={space("manager")} />);

    const group = await screen.findByRole("combobox", { name: "Role of Analysts" });
    expect(Array.from(group.querySelectorAll("option")).map((option) => option.value)).toEqual([
      "participant",
      "viewer",
    ]);
    const person = screen.getByRole("combobox", { name: "Role of Olga" });
    expect(Array.from(person.querySelectorAll("option")).map((option) => option.value)).toEqual([
      "manager",
      "participant",
      "viewer",
    ]);
  });

  it("adds a found person as a viewer to the whole current set", async () => {
    renderWithQueries(<SpaceMembersEditor space={space("manager")} />);
    await screen.findByText("Olga");

    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "iv" } });
    fireEvent.click(await screen.findByRole("button", { name: "Add Ivan" }));

    await waitFor(() =>
      expect(api.replaceSpaceMembers).toHaveBeenCalledWith("s-1", {
        managerUserIds: ["u-olga"],
        participantUserIds: [],
        participantGroupIds: ["g-1"],
        viewerUserIds: ["u-ivan"],
        viewerGroupIds: [],
      })
    );
  });

  it("changes a role over the whole set", async () => {
    renderWithQueries(<SpaceMembersEditor space={space("manager")} />);

    fireEvent.change(await screen.findByRole("combobox", { name: "Role of Analysts" }), {
      target: { value: "viewer" },
    });

    await waitFor(() =>
      expect(api.replaceSpaceMembers).toHaveBeenCalledWith("s-1", {
        managerUserIds: ["u-olga"],
        participantUserIds: [],
        participantGroupIds: [],
        viewerUserIds: [],
        viewerGroupIds: ["g-1"],
      })
    );
  });

  it("lets a member who is not a manager read the members and leave, and nothing else", async () => {
    signIn("u-ivan", []);
    vi.mocked(api.listSpaceMembers).mockResolvedValue([
      member("m-1", "manager", { user: olga }),
      member("m-3", "viewer", { user: ivan }),
    ]);
    renderWithQueries(<SpaceMembersEditor space={space("viewer")} />);

    await screen.findByText("Ivan");
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByText(/reads every conversation/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Olga" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove Ivan" }));
    await waitFor(() => expect(api.removeSpaceMember).toHaveBeenCalledWith("s-1", "m-3"));
  });

  it("shows the server's refusal, such as a space left without a manager", async () => {
    const refusal = new (await import("@/lib/errors")).LocalizedError("spaceLastManager");
    vi.mocked(api.replaceSpaceMembers).mockRejectedValue(refusal);
    renderWithQueries(<SpaceMembersEditor space={space("manager")} />);

    fireEvent.change(await screen.findByRole("combobox", { name: "Role of Olga" }), {
      target: { value: "viewer" },
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("A space needs at least one manager");
  });
});
