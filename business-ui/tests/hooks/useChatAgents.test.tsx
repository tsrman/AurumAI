import { renderHook, waitFor } from "@testing-library/react";
import * as React from "react";
import { vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useChatAgents } from "@/hooks/useChatAgents";
import { getChatAgents } from "@/lib/chat-api";

const auth = vi.hoisted(() => ({ isAuthenticated: false }));

vi.mock("@/providers/AuthProvider", () => ({ useAuth: () => auth }));
vi.mock("@/lib/chat-api", () => ({ getChatAgents: vi.fn() }));

function wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useChatAgents", () => {
  beforeEach(() => {
    vi.mocked(getChatAgents).mockReset().mockResolvedValue([{ id: "hermes" }]);
    auth.isAuthenticated = false;
  });

  it("asks nothing before sign-in is ready, and asks once it is", async () => {
    const { result, rerender } = renderHook(() => useChatAgents(), { wrapper });

    expect(getChatAgents).not.toHaveBeenCalled();

    auth.isAuthenticated = true;
    rerender();

    await waitFor(() => expect(result.current.data).toEqual([{ id: "hermes" }]));
    expect(getChatAgents).toHaveBeenCalledTimes(1);
  });

  it("asks nothing when the caller turns it off", () => {
    auth.isAuthenticated = true;

    renderHook(() => useChatAgents({ enabled: false }), { wrapper });

    expect(getChatAgents).not.toHaveBeenCalled();
  });
});
