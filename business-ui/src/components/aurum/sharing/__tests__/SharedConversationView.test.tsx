import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { SharedConversationView } from "../SharedConversationView";
import * as chat from "@/lib/chat-api";
import * as sharing from "@/lib/sharing-api";
import * as questions from "@/lib/questions-api";
import { useAppShell } from "@/hooks/useAppShell";
import { useHistory } from "@/hooks/useHistory";
import { useAuth } from "@/providers/AuthProvider";
import { renderWithQueries } from "./harness";

vi.mock("@/lib/chat-api", async (original) => ({
  ...(await original<typeof import("@/lib/chat-api")>()),
  getConversation: vi.fn(),
  streamChat: vi.fn(),
  cancelChat: vi.fn(),
}));
vi.mock("@/lib/sharing-api", async (original) => ({
  ...(await original<typeof import("@/lib/sharing-api")>()),
  getConversationHead: vi.fn(),
  copyConversation: vi.fn(),
}));
vi.mock("@/lib/questions-api", () => ({
  listQuestions: vi.fn(),
  getActiveTurn: vi.fn(),
  answerQuestion: vi.fn(),
  subscribeTurnEvents: vi.fn(() => ({ cancel: vi.fn() })),
}));
vi.mock("@/lib/web-sources-api", () => ({ loadSourcesForMessage: vi.fn(async () => []) }));
vi.mock("@/hooks/useAppShell");
vi.mock("@/hooks/useHistory");
vi.mock("@/providers/AuthProvider");
const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, push: vi.fn() }) }));

const openConversation = vi.fn();

function conversation(lastMessageAt: string, extra: string[] = [], access: "viewer" | "participant" = "viewer") {
  return {
    conversation: {
      id: "c-1",
      title: "Plan",
      model: "m",
      temperature: 0.7,
      status: "active",
      lastMessageAt,
      createdAt: "2026-12-05T09:00:00Z",
      messageCount: 0,
      access,
      agentDefinitionId: access === "participant" ? "agent-1" : null,
      owner: { id: "u-owner", name: "Olga Owner" },
    },
    messages: [
      { id: "m-1", role: "user", content: "What is the plan?", createdAt: "2026-12-05T09:00:01Z", author: { id: "u-owner", name: "Olga Owner" } },
      {
        id: "m-2",
        role: "assistant",
        content: "Ship it.",
        createdAt: "2026-12-05T09:00:02Z",
        previews: [{ previewId: "11111111-2222-3333-4444-555555555555", port: 3000 }],
      },
      ...extra.map((content, index) => ({ id: `x-${index}`, role: "assistant", content, createdAt: "2026-12-05T09:01:00Z" })),
    ],
  } as unknown as Awaited<ReturnType<typeof chat.getConversation>>;
}

const signedIn = (isAuthenticated: boolean) =>
  vi.mocked(useAuth).mockReturnValue({
    isAuthenticated,
    user: { userId: "u-me" },
  } as unknown as ReturnType<typeof useAuth>);

const open = () => renderWithQueries(<SharedConversationView conversationId="c-1" />);

describe("SharedConversationView", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    vi.mocked(useAppShell).mockReturnValue({
      agents: [],
      myAgents: [],
      activeConversationId: "own-conversation",
      setDrawerSource: vi.fn(),
      drawerSource: null,
    } as unknown as ReturnType<typeof useAppShell>);
    signedIn(true);
    vi.mocked(useHistory).mockReturnValue({ openConversation } as unknown as ReturnType<typeof useHistory>);
    vi.mocked(chat.getConversation).mockResolvedValue(conversation("2026-12-05T09:00:02Z"));
    vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "2026-12-05T09:00:02Z" });
    vi.mocked(questions.getActiveTurn).mockResolvedValue(null);
    vi.mocked(questions.listQuestions).mockResolvedValue([
      {
        questionId: "q-1",
        text: "Which region?",
        status: "pending",
        options: [{ id: "eu", label: "Europe" }],
        createdAt: "2026-12-05T09:00:03Z",
        expiresAt: "2026-12-06T09:00:03Z",
        version: 1,
      },
    ] as unknown as Awaited<ReturnType<typeof questions.listQuestions>>);
  });

  it("shows the conversation with its authors and offers nothing that writes", async () => {
    open();
    expect(await screen.findByText("What is the plan?")).toBeInTheDocument();
    expect(screen.getByText("Shared by Olga Owner · read only")).toBeInTheDocument();
    expect(screen.getByText("Olga Owner")).toBeInTheDocument();
    expect(await screen.findByText("Which region?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Europe" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();
    expect(screen.getByText("Only the owner can open this app preview")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open" })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("asks for nothing before the sign-in is restored, as after a reload", async () => {
    signedIn(false);
    open();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the conversation...");
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(chat.getConversation).not.toHaveBeenCalled();
    expect(questions.listQuestions).not.toHaveBeenCalled();
    expect(questions.getActiveTurn).not.toHaveBeenCalled();
  });

  it("continues in a copy with a title in the reader's language", async () => {
    vi.mocked(sharing.copyConversation).mockResolvedValue({ id: "c-2", replacedModel: null } as never);
    open();
    const button = await screen.findByRole("button", { name: "Continue in my copy" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(openConversation).toHaveBeenCalledWith("c-2"));
    expect(sharing.copyConversation).toHaveBeenCalledTimes(1);
    expect(sharing.copyConversation).toHaveBeenCalledWith("c-1", "Plan (copy)");
  });

  it("says so before opening a copy that runs on another model", async () => {
    vi.mocked(sharing.copyConversation).mockResolvedValue({ id: "c-2", model: "small", replacedModel: "big" } as never);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Continue in my copy" }));
    expect(await screen.findByRole("status")).toHaveTextContent("big");
    expect(openConversation).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Open my copy" }));
    expect(openConversation).toHaveBeenCalledWith("c-2");
  });

  it("loads the messages again when the conversation has moved on", async () => {
    const { client } = open();
    await screen.findByText("Ship it.");
    vi.mocked(chat.getConversation).mockResolvedValue(conversation("2026-12-05T09:01:00Z", ["A later answer."]));
    vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "2026-12-05T09:01:00Z" });
    await act(() => client.refetchQueries({ queryKey: ["shared-conversation", "c-1", "head"] }));
    expect(await screen.findByText("A later answer.")).toBeInTheDocument();
  });

  it("drops what it showed once access has ended", async () => {
    const { client } = open();
    await screen.findByText("Ship it.");
    vi.mocked(sharing.getConversationHead).mockRejectedValue({ response: { status: 403 } });
    await act(() => client.refetchQueries({ queryKey: ["shared-conversation", "c-1", "head"] }));
    expect(await screen.findByText("This conversation is no longer shared with you.")).toBeInTheDocument();
    expect(screen.queryByText("Ship it.")).not.toBeInTheDocument();
  });

  describe("as a participant", () => {
    const turn = (actor: { id: string; name: string } | null) => ({
      turnId: "t-1",
      status: "active" as const,
      version: 1,
      actor,
      questions: [],
    });

    beforeEach(() => {
      vi.mocked(chat.getConversation).mockResolvedValue(conversation("2026-12-05T09:00:02Z", [], "participant"));
      vi.mocked(questions.listQuestions).mockResolvedValue([]);
    });

    it("offers a composer, says that the owner's settings apply, and still keeps the copy", async () => {
      open();
      expect(await screen.findByText("Shared by Olga Owner · you can write")).toBeInTheDocument();
      expect(screen.getByRole("textbox", { name: "Message" })).toBeInTheDocument();
      expect(screen.getByText(/uses the model and agent the owner chose/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Continue in my copy" })).toBeInTheDocument();
      // Nothing that changes the conversation's settings, or takes uploads.
      expect(screen.queryByRole("button", { name: "Attach file" })).not.toBeInTheDocument();
    });

    it("sends a message with the conversation's own model and agent", async () => {
      vi.mocked(chat.streamChat).mockImplementation(({ onOpen }) => {
        onOpen?.();
        return { cancel: vi.fn() };
      });
      open();
      fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), { target: { value: "And the budget?" } });
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      await waitFor(() => expect(chat.streamChat).toHaveBeenCalledTimes(1));
      const sent = vi.mocked(chat.streamChat).mock.calls[0][0];
      expect(sent).toMatchObject({
        conversation_id: "c-1",
        model: "m",
        agentDefinitionId: "agent-1",
        messages: [{ role: "user", content: "And the budget?" }],
      });
      expect(sent.workflowId).toBeUndefined();
      expect(sent.agent).toBeUndefined();
      expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("");
    });

    it("loads the answer when the turn ends", async () => {
      open();
      await screen.findByText("Ship it.");
      vi.mocked(chat.getConversation).mockResolvedValue(conversation("2026-12-05T09:02:00Z", ["The budget is fixed."], "participant"));
      fireEvent.change(screen.getByRole("textbox", { name: "Message" }), { target: { value: "And the budget?" } });
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      await waitFor(() => expect(chat.streamChat).toHaveBeenCalled());
      await act(async () => vi.mocked(chat.streamChat).mock.calls[0][0].onEvent({ type: "done", data: {} } as never));
      expect(await screen.findByText("The budget is fixed.")).toBeInTheDocument();
    });

    it("explains a refusal because another message is being answered", async () => {
      vi.mocked(chat.streamChat).mockImplementation(({ onError }) => {
        onError?.(new chat.StreamRefusedError(409, "Conversation already has an active turn"));
        return { cancel: vi.fn() };
      });
      open();
      fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), { target: { value: "Hello" } });
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/another message is being answered/i);
      // What was written is kept, to be sent again.
      expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Hello");
    });

    it("explains a refusal because of what the conversation uses", async () => {
      vi.mocked(chat.streamChat).mockImplementation(({ onError }) => {
        onError?.(new chat.StreamRefusedError(403, "Agent dependencies are not accessible"));
        return { cancel: vi.fn() };
      });
      open();
      fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), { target: { value: "Hello" } });
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/cannot answer you/i);
    });

    it("waits while someone else is answered, and says who", async () => {
      vi.mocked(questions.getActiveTurn).mockResolvedValue(turn({ id: "u-owner", name: "Olga Owner" }));
      open();
      expect(await screen.findByText("Olga Owner's message is being answered…")).toBeInTheDocument();
      expect(screen.getByRole("textbox", { name: "Message" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    });

    it("lets a participant answer the questions of their own turn only", async () => {
      const question = {
        questionId: "q-1",
        turnId: "t-1",
        text: "Which region?",
        status: "pending",
        options: [{ id: "eu", label: "Europe" }],
        createdAt: "2026-12-05T09:00:03Z",
        expiresAt: "2026-12-06T09:00:03Z",
        version: 1,
      } as unknown as Awaited<ReturnType<typeof questions.listQuestions>>[number];
      vi.mocked(questions.listQuestions).mockResolvedValue([question]);
      vi.mocked(questions.getActiveTurn).mockResolvedValue(turn({ id: "u-me", name: "Me" }));
      const own = open();
      expect(await screen.findByRole("button", { name: "Europe" })).toBeInTheDocument();
      expect(screen.getByText("Your message is being answered…")).toBeInTheDocument();
      own.unmount();

      vi.mocked(questions.getActiveTurn).mockResolvedValue(turn({ id: "u-owner", name: "Olga Owner" }));
      open();
      expect(await screen.findByText("Which region?")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Europe" })).not.toBeInTheDocument();
      expect(screen.getByText("Only Olga Owner can answer")).toBeInTheDocument();
    });

    it("lets a participant stop their own answer, and only that", async () => {
      vi.mocked(chat.cancelChat).mockResolvedValue(undefined);
      vi.mocked(questions.getActiveTurn).mockResolvedValue(turn({ id: "u-me", name: "Me" }));
      const own = open();
      fireEvent.click(await screen.findByRole("button", { name: "Stop generating" }));
      await waitFor(() => expect(chat.cancelChat).toHaveBeenCalledWith("c-1"));
      own.unmount();

      vi.mocked(questions.getActiveTurn).mockResolvedValue(turn({ id: "u-owner", name: "Olga Owner" }));
      open();
      await screen.findByText("Olga Owner's message is being answered…");
      expect(screen.queryByRole("button", { name: "Stop generating" })).not.toBeInTheDocument();
    });

    it("follows the conversation as a viewer does", async () => {
      const { client } = open();
      await screen.findByText("Ship it.");
      vi.mocked(chat.getConversation).mockResolvedValue(conversation("2026-12-05T09:01:00Z", ["A later answer."], "participant"));
      vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "2026-12-05T09:01:00Z" });
      await act(() => client.refetchQueries({ queryKey: ["shared-conversation", "c-1", "head"] }));
      expect(await screen.findByText("A later answer.")).toBeInTheDocument();
    });
  });
});
