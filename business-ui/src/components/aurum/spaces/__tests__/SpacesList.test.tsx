import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { SpacesList } from "../SpacesList";
import * as api from "@/lib/spaces-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "../../sharing/__tests__/harness";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/spaces-api", async (original) => ({
  ...(await original<typeof import("@/lib/spaces-api")>()),
  listSpaces: vi.fn(),
  createSpace: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

const space: api.Space = {
  id: "s-1",
  name: "Analytics",
  role: "participant",
  memberCount: 3,
  conversationCount: 1,
  createdAt: "2026-12-08T10:00:00Z",
};

function allow(creating: boolean) {
  vi.mocked(useAuth).mockReturnValue({
    isAuthenticated: true,
    hasCapability: (key: string) => creating && key === "spaces.create",
  } as unknown as ReturnType<typeof useAuth>);
}

describe("SpacesList", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    allow(true);
    vi.mocked(api.listSpaces).mockResolvedValue([space]);
  });

  it("links each space with its role and its sizes", async () => {
    renderWithQueries(<SpacesList />);

    const link = await screen.findByRole("link", { name: /Analytics/ });
    expect(link).toHaveAttribute("href", "/spaces/s-1");
    expect(link).toHaveTextContent("3 members · 1 conversation");
    expect(link).toHaveTextContent("Participant");
  });

  it("offers a new space to someone who may create one, and opens it once made", async () => {
    vi.mocked(api.createSpace).mockResolvedValue({ ...space, id: "s-2", name: "Legal", role: "manager" });
    renderWithQueries(<SpacesList />);

    fireEvent.change(await screen.findByRole("textbox", { name: "Name of the new space" }), {
      target: { value: "  Legal " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create space" }));

    await waitFor(() => expect(api.createSpace).toHaveBeenCalledWith("Legal"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/spaces/s-2"));
  });

  it("does not offer it to everyone else, and says what to do instead", async () => {
    allow(false);
    vi.mocked(api.listSpaces).mockResolvedValue([]);
    renderWithQueries(<SpacesList />);

    expect(await screen.findByText(/Ask an administrator for the right to create spaces/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create space" })).not.toBeInTheDocument();
  });

  it("says plainly when the server refuses", async () => {
    vi.mocked(api.createSpace).mockRejectedValue(new Error("boom"));
    renderWithQueries(<SpacesList />);

    fireEvent.change(await screen.findByRole("textbox", { name: "Name of the new space" }), {
      target: { value: "Legal" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create space" }));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});
