import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { useConversationFollow } from "../useConversationFollow";
import * as sharing from "@/lib/sharing-api";

vi.mock("@/lib/sharing-api", () => ({ getConversationHead: vi.fn() }));

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

beforeEach(() => {
  vi.resetAllMocks();
});

test("reports a conversation that moved on after it was first seen, even a short turn between two looks", async () => {
  vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "t1", shared: true });
  const moved = vi.fn();
  const c = client();
  const { rerender } = renderHook(({ busy }) => useConversationFollow("c-1", busy, moved, 20), {
    wrapper: wrapper(c),
    initialProps: { busy: false },
  });
  await waitFor(() => expect(sharing.getConversationHead).toHaveBeenCalled());
  // The first look only records where the conversation stands.
  expect(moved).not.toHaveBeenCalled();

  vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "t2", shared: true });
  await waitFor(() => expect(moved).toHaveBeenCalledTimes(1));
  rerender({ busy: false });
  await new Promise((resolve) => setTimeout(resolve, 80));
  expect(moved).toHaveBeenCalledTimes(1);
});

test("does not report what this page is itself writing, and polls only a conversation that is shared", async () => {
  vi.mocked(sharing.getConversationHead).mockResolvedValueOnce({ lastMessageAt: "t1", shared: true });
  vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "t2", shared: true });
  const moved = vi.fn();
  const writing = renderHook(() => useConversationFollow("c-1", true, moved, 20), {
    wrapper: wrapper(client()),
  });
  await waitFor(() => expect(vi.mocked(sharing.getConversationHead).mock.calls.length).toBeGreaterThan(2));
  expect(moved).not.toHaveBeenCalled();
  writing.unmount();

  vi.mocked(sharing.getConversationHead).mockReset();
  vi.mocked(sharing.getConversationHead).mockResolvedValue({ lastMessageAt: "t1", shared: false });
  renderHook(() => useConversationFollow("c-2", false, moved, 20), { wrapper: wrapper(client()) });
  await new Promise((resolve) => setTimeout(resolve, 100));
  // Looked at once, to learn that nobody else can write in it, and then left alone.
  expect(sharing.getConversationHead).toHaveBeenCalledTimes(1);
});
