import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { vi } from "vitest";
import * as sharing from "@/lib/sharing-api";
import { AppShellProvider } from "@/providers/AppShellProvider";
import { useAppShell } from "@/hooks/useAppShell";
import { ChatHeader } from "@/components/aurum/chat/ChatHeader";

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: false, isLoading: false }),
}));
vi.mock("@/hooks/useModels", () => ({ useModels: () => ({ data: undefined }) }));
vi.mock("@/hooks/useSettings", () => ({ useSettings: () => ({ data: undefined }) }));
vi.mock("@/lib/sharing-api", () => ({ getConversationHead: vi.fn() }));

function Wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <AppShellProvider>{children}</AppShellProvider>
    </QueryClientProvider>
  );
}

function ActiveConversationSpy() {
  const { activeConversationId, setActiveConversationId } = useAppShell();
  return (
    <div>
      <button onClick={() => setActiveConversationId("conv-1")}>
        Set conversation
      </button>
      <span data-testid="active-conversation">
        {activeConversationId ?? "null"}
      </span>
    </div>
  );
}

test("renders active agent name and kind label", () => {
  render(<ChatHeader />, { wrapper: Wrapper });
  expect(screen.getByText("General assistant")).toBeInTheDocument();
  expect(screen.getByText("General-purpose helper")).toBeInTheDocument();
});

test("renders the New chat button", () => {
  render(<ChatHeader />, { wrapper: Wrapper });
  expect(screen.getByRole("button", { name: /New chat/i })).toBeInTheDocument();
});

test("New chat resets active conversation", () => {
  render(
    <>
      <ChatHeader />
      <ActiveConversationSpy />
    </>,
    { wrapper: Wrapper }
  );

  fireEvent.click(screen.getByRole("button", { name: /Set conversation/i }));
  expect(screen.getByTestId("active-conversation")).toHaveTextContent("conv-1");

  fireEvent.click(screen.getByRole("button", { name: /New chat/i }));
  expect(screen.getByTestId("active-conversation")).toHaveTextContent("null");
});

test("names the space the open conversation is in and links to it", async () => {
  vi.mocked(sharing.getConversationHead).mockResolvedValue({
    lastMessageAt: null,
    shared: true,
    space: { id: "s-1", name: "Analytics" },
  });
  render(
    <>
      <ChatHeader />
      <ActiveConversationSpy />
    </>,
    { wrapper: Wrapper }
  );
  expect(screen.queryByRole("link", { name: /Analytics/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Set conversation" }));

  const chip = await screen.findByRole("link", { name: "In the space Analytics" });
  expect(chip).toHaveAttribute("href", "/spaces/s-1");
});
