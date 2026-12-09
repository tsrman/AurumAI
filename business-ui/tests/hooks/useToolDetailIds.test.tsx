import { renderHook, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import { useToolDetailIds } from "@/hooks/useToolDetailIds";

const listDetails = vi.hoisted(() => vi.fn());
vi.mock("@/lib/tool-details-api", () => ({ listToolDetails: listDetails }));

beforeEach(() => {
  listDetails.mockReset();
});

test("lists the calls that have details once the turn is done", async () => {
  listDetails.mockResolvedValue([{ callId: "a" }, { callId: "b" }]);
  const { result } = renderHook(() => useToolDetailIds("conv", "turn", true));

  await waitFor(() => expect([...result.current]).toEqual(["a", "b"]));
  expect(listDetails).toHaveBeenCalledWith("conv", "turn");
});

test("asks for nothing while the turn runs, without a turn, or where it may not", () => {
  renderHook(() => useToolDetailIds("conv", "turn", false));
  renderHook(() => useToolDetailIds("conv", undefined, true));
  renderHook(() => useToolDetailIds(null, "turn", true));

  expect(listDetails).not.toHaveBeenCalled();
});

test("a list that cannot be loaded is an empty one", async () => {
  listDetails.mockImplementation(() => Promise.reject(new Error("500")));
  const { result } = renderHook(() => useToolDetailIds("conv", "turn", true));

  await waitFor(() => expect(listDetails).toHaveBeenCalled());
  expect(result.current.size).toBe(0);
});

import { keepsDetails } from "@/hooks/useToolDetailIds";

test("only the tools whose requests the platform keeps are worth asking about", () => {
  for (const id of ["hermes.terminal", "web_search", "web_read", "generate_image", "edit_image"]) {
    expect(keepsDetails(id)).toBe(true);
  }
  for (const id of [undefined, "some-skill-id", "ask_user"]) expect(keepsDetails(id)).toBe(false);
});
