import { fireEvent, render, screen, within } from "@testing-library/react";

import { describe, expect, it, test } from "vitest";
import { ToolCallRow } from "@/components/aurum/chat/ToolCallRow";
import { toolCallsFromHistory } from "@/lib/chat-api";

test("labels a Hermes tool by its kind and shows no detail", () => {
  render(
    <ToolCallRow
      tool={{
        callId: "hermes-1-0",
        toolId: "hermes.terminal",
        name: "Running commands",
        detail: '{"tool":"hermes.terminal","status":"completed"}',
        state: "done",
      }}
    />
  );

  expect(screen.getByText("Running commands")).toBeInTheDocument();
  expect(screen.queryByText(/status/)).not.toBeInTheDocument();
});

test("an unknown Hermes kind falls back to a generic label", () => {
  render(<ToolCallRow tool={{ toolId: "hermes.surprise", name: "x", detail: "", state: "run" }} />);

  expect(screen.getByText("Using a tool")).toBeInTheDocument();
});

test("a reloaded Hermes turn keeps its tool ids", () => {
  const [tool] = toolCallsFromHistory(
    [{ call_id: "hermes-1-0", tool: "hermes.files", label: "Working with files" }],
    { "hermes-1-0": { tool: "hermes.files", status: "completed" } }
  );

  expect(tool.toolId).toBe("hermes.files");
  render(<ToolCallRow tool={tool} />);
  expect(screen.getByText("Working with files")).toBeInTheDocument();
});

const skill = {
  callId: "call-1",
  name: "search",
  detail: '{"q":"docs"}\n{"skill_id":"search","output":"3 hits"}',
  args: { q: "docs" },
  result: { skill_id: "search", output: "3 hits" },
  state: "done" as const,
};

describe("a card of an ordinary tool or skill", () => {
  it("opens to show what was asked and what came back, and closes again", () => {
    render(<ToolCallRow tool={skill} />);
    const toggle = screen.getByRole("button", { name: /search/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Request")).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const request = screen.getByRole("region", { name: "Details of search" });
    expect(within(request).getByText("Request")).toBeInTheDocument();
    expect(within(request).getByText(/"q": "docs"/)).toBeInTheDocument();
    expect(within(request).getByText("Result")).toBeInTheDocument();
    expect(within(request).getByText(/3 hits/)).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(screen.queryByText("Request")).not.toBeInTheDocument();
  });

  it("shows a result that is text as text, and the commands of a code skill", () => {
    render(
      <ToolCallRow
        tool={{ ...skill, result: { skill_id: "search", output: "line one\nline two" }, log: ["$ ls", "exit code 0"] }}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /search/ }));
    expect(screen.getByText(/line one/)).toBeInTheDocument();
    expect(screen.getByText("Commands")).toBeInTheDocument();
    expect(screen.getByText(/\$ ls/)).toBeInTheDocument();
  });

  it("cuts a very long result for display and says so", () => {
    render(<ToolCallRow tool={{ ...skill, result: { output: "x".repeat(60_000) } }} />);
    fireEvent.click(screen.getByRole("button", { name: /search/ }));
    expect(screen.getByText(/Cut for display/)).toBeInTheDocument();
  });

  it("is not a button when there is nothing to open", () => {
    render(<ToolCallRow tool={{ callId: "w-1", toolId: "web_search", name: "Searching sources", detail: "", result: { status: "completed" }, state: "done" }} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Searching sources")).toBeInTheDocument();
  });

  it("a Hermes card stays closed: its arguments never reach the browser", () => {
    render(<ToolCallRow tool={{ callId: "h", toolId: "hermes.terminal", name: "x", detail: "", args: { cmd: "ls" }, state: "done" }} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

test("a reloaded turn keeps the arguments and the result of a skill apart", () => {
  const [tool] = toolCallsFromHistory(
    [{ call_id: "call-1", skill_id: "search", args: { q: "docs" } }],
    { "call-1": { skill_id: "search", output: "3 hits" } }
  );
  expect(tool.args).toEqual({ q: "docs" });
  expect(tool.result).toEqual({ skill_id: "search", output: "3 hits" });
});
