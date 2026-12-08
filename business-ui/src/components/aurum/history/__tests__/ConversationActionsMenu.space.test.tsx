import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConversationActionsMenu } from "../ConversationActionsMenu";
import { useAuth } from "@/providers/AuthProvider";

vi.mock("@/providers/AuthProvider");
vi.mock("../../spaces/AddToSpaceDialog", () => ({
  AddToSpaceDialog: ({ space }: { space: { name: string } | null }) => <div>dialog {space?.name ?? "none"}</div>,
}));

function allow(sharing: boolean) {
  vi.mocked(useAuth).mockReturnValue({
    hasCapability: (key: string) => sharing && key === "conversations.share",
  } as unknown as ReturnType<typeof useAuth>);
}

function open(space: { id: string; name: string } | null) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConversationActionsMenu
        conversationTitle="Plan"
        isDeleting={false}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        space={{ conversationId: "c-1", space }}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole("button", { name: "Actions" }));
}

describe("ConversationActionsMenu: spaces", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("offers Add to space to those who may share", () => {
    allow(true);
    open(null);

    fireEvent.click(screen.getByRole("menuitem", { name: "Add to space" }));

    expect(screen.getByText("dialog none")).toBeInTheDocument();
  });

  it("does not offer it to those who may not, unless the conversation is already in a space", () => {
    allow(false);
    open(null);

    expect(screen.queryByRole("menuitem", { name: /space/i })).not.toBeInTheDocument();
  });

  it("names the space a conversation is in, so that it can be taken out even without the right to share", () => {
    allow(false);
    open({ id: "s-1", name: "Analytics" });

    fireEvent.click(screen.getByRole("menuitem", { name: "Space: Analytics" }));

    expect(screen.getByText("dialog Analytics")).toBeInTheDocument();
  });
});
