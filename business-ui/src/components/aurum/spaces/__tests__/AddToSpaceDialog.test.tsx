import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { AddToSpaceDialog } from "../AddToSpaceDialog";
import * as api from "@/lib/spaces-api";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "../../sharing/__tests__/harness";

vi.mock("@/lib/spaces-api", async (original) => ({
  ...(await original<typeof import("@/lib/spaces-api")>()),
  listSpaces: vi.fn(),
  putConversationInSpace: vi.fn(),
  takeConversationOutOfSpace: vi.fn(),
}));
vi.mock("@/providers/AuthProvider");

const space = (id: string, name: string, role: api.SpaceRole): api.Space => ({
  id,
  name,
  role,
  memberCount: 2,
  conversationCount: 0,
  createdAt: "2026-12-08T10:00:00Z",
});

describe("AddToSpaceDialog", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true } as ReturnType<typeof useAuth>);
    vi.mocked(api.listSpaces).mockResolvedValue([
      space("s-1", "Analytics", "manager"),
      space("s-2", "Legal", "participant"),
      space("s-3", "Readers", "viewer"),
    ]);
    vi.mocked(api.putConversationInSpace).mockResolvedValue(space("s-2", "Legal", "participant"));
    vi.mocked(api.takeConversationOutOfSpace).mockResolvedValue(undefined);
  });

  it("says that every member will read it, and offers only spaces one may put a conversation in", async () => {
    renderWithQueries(<AddToSpaceDialog conversationId="c-1" space={null} onClose={vi.fn()} />);

    expect(await screen.findByText(/Every member of the space will read this conversation/)).toHaveTextContent(
      /whole history/
    );
    const choices = await screen.findByRole("combobox", { name: "Space" });
    await waitFor(() =>
      expect(Array.from(choices.querySelectorAll("option")).map((option) => option.textContent)).toEqual([
        "",
        "Analytics",
        "Legal",
      ])
    );
  });

  it("puts the conversation in the chosen space and closes", async () => {
    const onClose = vi.fn();
    renderWithQueries(<AddToSpaceDialog conversationId="c-1" space={null} onClose={onClose} />);
    const choices = await screen.findByRole("combobox", { name: "Space" });
    await waitFor(() => expect(choices.querySelectorAll("option").length).toBe(3));

    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    fireEvent.change(choices, { target: { value: "s-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => expect(api.putConversationInSpace).toHaveBeenCalledWith("c-1", "s-2"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("says when there is no space to put it in", async () => {
    vi.mocked(api.listSpaces).mockResolvedValue([space("s-3", "Readers", "viewer")]);
    renderWithQueries(<AddToSpaceDialog conversationId="c-1" space={null} onClose={vi.fn()} />);

    expect(await screen.findByText("You are not a manager or participant of any space.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  });

  it("names the space a conversation is in and takes it out", async () => {
    renderWithQueries(
      <AddToSpaceDialog conversationId="c-1" space={{ id: "s-1", name: "Analytics" }} onClose={vi.fn()} />
    );

    expect(await screen.findByText('In the space "Analytics"')).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Take out of the space" }));

    await waitFor(() => expect(api.takeConversationOutOfSpace).toHaveBeenCalledWith("c-1"));
  });

  it("explains a refusal", async () => {
    const { LocalizedError } = await import("@/lib/errors");
    vi.mocked(api.putConversationInSpace).mockRejectedValue(new LocalizedError("conversationInSpace"));
    renderWithQueries(<AddToSpaceDialog conversationId="c-1" space={null} onClose={vi.fn()} />);
    const choices = await screen.findByRole("combobox", { name: "Space" });
    await waitFor(() => expect(choices.querySelectorAll("option").length).toBe(3));

    fireEvent.change(choices, { target: { value: "s-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("This conversation is in another space");
  });
});
