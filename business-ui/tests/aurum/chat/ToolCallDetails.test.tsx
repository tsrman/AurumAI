import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { vi } from "vitest";
import { ToolCallRow } from "@/components/aurum/chat/ToolCallRow";

const getDetail = vi.hoisted(() => vi.fn());
const listDetails = vi.hoisted(() => vi.fn());
vi.mock("@/lib/tool-details-api", () => ({ getToolDetail: getDetail, listToolDetails: listDetails }));

const hermes = {
  callId: "hermes-abc",
  toolId: "hermes.terminal",
  name: "Running commands",
  detail: "",
  state: "done" as const,
};
const source = { conversationId: "conv-1", turnId: "turn-1" };
const detail = {
  callId: "hermes-abc",
  tool: "hermes.terminal",
  status: "completed",
  durationMs: 1500,
  arguments: "ls -la /workspace",
  output: "total 0",
  argumentsTruncated: false,
  outputTruncated: false,
};

beforeEach(() => {
  getDetail.mockReset();
  listDetails.mockReset();
});

test("a Hermes card with details opens, fetches them once, and shows request, result and time", async () => {
  getDetail.mockResolvedValue(detail);
  render(<ToolCallRow tool={hermes} details={source} />);
  const toggle = screen.getByRole("button", { name: /Running commands/ });
  expect(getDetail).not.toHaveBeenCalled();

  fireEvent.click(toggle);
  const panel = screen.getByRole("region", { name: "Details of Running commands" });
  expect(within(panel).getByText("Loading…")).toBeInTheDocument();
  expect(await within(panel).findByText("ls -la /workspace")).toBeInTheDocument();
  expect(within(panel).getByText("total 0")).toBeInTheDocument();
  expect(within(panel).getByText("Request")).toBeInTheDocument();
  expect(within(panel).getByText("Result")).toBeInTheDocument();
  expect(within(panel).getByText(/1\.5 s/)).toBeInTheDocument();
  expect(getDetail).toHaveBeenCalledWith("conv-1", "turn-1", "hermes-abc");

  fireEvent.click(toggle);
  fireEvent.click(toggle);
  await screen.findByText("ls -la /workspace");
  expect(getDetail).toHaveBeenCalledTimes(1);
});

test("a call whose output Hermes did not report says so instead of showing an empty result", async () => {
  getDetail.mockResolvedValue({ ...detail, output: null, durationMs: null });
  render(<ToolCallRow tool={hermes} details={source} />);
  fireEvent.click(screen.getByRole("button", { name: /Running commands/ }));

  expect(await screen.findByText("ls -la /workspace")).toBeInTheDocument();
  expect(screen.getByText("Hermes did not report what this call returned.")).toBeInTheDocument();
  expect(screen.queryByText("Result")).not.toBeInTheDocument();
  expect(screen.getByText("Completed")).toBeInTheDocument();
});

test("a failed call says so, and a cut output is marked as cut", async () => {
  getDetail.mockResolvedValue({ ...detail, status: "failed", outputTruncated: true });
  render(<ToolCallRow tool={hermes} details={source} />);
  fireEvent.click(screen.getByRole("button", { name: /Running commands/ }));

  expect(await screen.findByText(/Failed/)).toBeInTheDocument();
  expect(screen.getByText(/The output was cut\./)).toBeInTheDocument();
});

test("details that cannot be loaded are said to be unavailable", async () => {
  getDetail.mockImplementation(() => Promise.reject(new Error("404")));
  render(<ToolCallRow tool={hermes} details={source} />);
  fireEvent.click(screen.getByRole("button", { name: /Running commands/ }));

  await waitFor(() => expect(screen.getByText("The details are not available.")).toBeInTheDocument());
});

test("a Hermes card without details stays closed and asks for nothing", () => {
  render(<ToolCallRow tool={hermes} />);

  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  expect(getDetail).not.toHaveBeenCalled();
});

test("a web search card with details shows what was asked and no note about missing output", async () => {
  getDetail.mockResolvedValue({
    ...detail,
    callId: "call-web",
    tool: "web_search",
    arguments: "gold price today",
    output: null,
    durationMs: 800,
  });
  const search = { callId: "call-web", toolId: "web_search", name: "Searching sources", detail: "", state: "done" as const };
  render(<ToolCallRow tool={search} details={source} />);
  fireEvent.click(screen.getByRole("button", { name: /Searching sources/ }));

  expect(await screen.findByText("gold price today")).toBeInTheDocument();
  expect(screen.getByText(/0\.8 s/)).toBeInTheDocument();
  expect(screen.queryByText("Hermes did not report what this call returned.")).not.toBeInTheDocument();
  expect(screen.queryByText("Result")).not.toBeInTheDocument();
});

test("a web card the server has no details for stays a plain status row", () => {
  const search = { callId: "call-web", toolId: "web_search", name: "Searching sources", detail: "", state: "done" as const };
  render(<ToolCallRow tool={search} />);
  expect(screen.queryByRole("button", { name: /Searching sources/ })).not.toBeInTheDocument();
});
