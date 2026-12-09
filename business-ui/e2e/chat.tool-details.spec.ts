import { test, expect } from "@playwright/test";
import { login } from "./helpers/auth";

/**
 * A Hermes card opens to show the details the server keeps for the sender of the turn. The
 * stream and the two detail routes are scripted, so this exercises only the browser's side:
 * which cards can be opened, what an opened one shows, and that a card the server does not
 * list stays closed. The route and its refusals are tested in business-backend.
 */
const TURN = "11111111-1111-4111-8111-111111111111";

function sse(calls = [
  { call_id: "hermes-aaa", tool: "hermes.terminal", label: "Running commands" },
  { call_id: "hermes-bbb", tool: "hermes.files", label: "Working with files" },
]): string {
  return (
    `event: message-start\ndata: {"turn_id": "${TURN}"}\n\n` +
    calls
      .map(
        (call) =>
          `event: tool-calls\ndata: ${JSON.stringify({ calls: [call], turn_id: TURN })}\n\n` +
          `event: tool-result\ndata: ${JSON.stringify({ call_id: call.call_id, tool: call.tool, label: call.label, result: { tool: call.tool, status: "completed" }, turn_id: TURN })}\n\n`
      )
      .join("") +
    `event: content-delta\ndata: {"delta": "Done."}\n\n` +
    `event: message-end\ndata: {"content": "Done."}\n\n` +
    `event: done\ndata: {}\n\n`
  );
}

test.describe("Chat: details of a Hermes call", () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test("only the cards the server lists can be opened, and an opened one shows its details", async ({ page }) => {
    await page.route("**/v1/chat/stream", (route) =>
      route.fulfill({ status: 200, contentType: "text/event-stream", body: sse() })
    );
    const asked: string[] = [];
    await page.route(`**/v1/conversations/*/turns/${TURN}/tool-details`, (route) => {
      asked.push("list");
      return route.fulfill({
        json: { data: [{ callId: "hermes-aaa", tool: "hermes.terminal", status: "completed", durationMs: 1500 }], meta: {} },
      });
    });
    await page.route(`**/v1/conversations/*/turns/${TURN}/tool-details/hermes-aaa`, (route) => {
      asked.push("detail");
      return route.fulfill({
        json: {
          data: {
            callId: "hermes-aaa", tool: "hermes.terminal", status: "completed", durationMs: 1500,
            arguments: "ls -la /workspace", output: "total 0", argumentsTruncated: false, outputTruncated: true,
          },
          meta: {},
        },
      });
    });

    await page.getByLabel("Message").fill("List my files");
    await page.getByLabel("Send").click();

    const opened = page.getByRole("button", { name: "Running commands: Done" });
    await expect(opened).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("Working with files")).toBeVisible();
    await expect(page.getByRole("button", { name: /Working with files/ })).toHaveCount(0);
    expect(asked).toEqual(["list"]);

    await opened.click();
    const details = page.getByRole("region", { name: "Details of Running commands" });
    await expect(details.getByText("ls -la /workspace")).toBeVisible();
    await expect(details.getByText("total 0")).toBeVisible();
    await expect(details.getByText(/1\.5 s/)).toBeVisible();
    await expect(details.getByText("The output was cut.")).toBeVisible();
    expect(asked).toEqual(["list", "detail"]);
  });

  test("for a reader who did not send the turn the server lists nothing and no card opens", async ({ page }) => {
    await page.route("**/v1/chat/stream", (route) =>
      route.fulfill({ status: 200, contentType: "text/event-stream", body: sse() })
    );
    await page.route(`**/v1/conversations/*/turns/${TURN}/tool-details`, (route) =>
      route.fulfill({ json: { data: [], meta: {} } })
    );

    await page.getByLabel("Message").fill("List my files");
    await page.getByLabel("Send").click();

    await expect(page.locator('[aria-label="Running commands: Done"]')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole("button", { name: /Running commands/ })).toHaveCount(0);
  });

  test("a web search card opens to show what was asked, and says nothing of missing output", async ({ page }) => {
    const search = { call_id: "web-1", tool: "web_search", label: "Searching sources" };
    await page.route("**/v1/chat/stream", (route) =>
      route.fulfill({ status: 200, contentType: "text/event-stream", body: sse([search]) })
    );
    await page.route(`**/v1/conversations/*/turns/${TURN}/tool-details`, (route) =>
      route.fulfill({ json: { data: [{ callId: "web-1", tool: "web_search", status: "completed", durationMs: 800 }], meta: {} } })
    );
    await page.route(`**/v1/conversations/*/turns/${TURN}/tool-details/web-1`, (route) =>
      route.fulfill({
        json: {
          data: {
            callId: "web-1", tool: "web_search", status: "completed", durationMs: 800,
            arguments: "gold price today", output: null, argumentsTruncated: false, outputTruncated: false,
          },
          meta: {},
        },
      })
    );

    await page.getByLabel("Message").fill("What is gold today?");
    await page.getByLabel("Send").click();

    await page.getByRole("button", { name: "Searching sources: Done" }).click({ timeout: 15_000 });
    const details = page.getByRole("region", { name: "Details of Searching sources" });
    await expect(details.getByText("gold price today")).toBeVisible();
    await expect(details.getByText(/0\.8 s/)).toBeVisible();
    await expect(details.getByText("Hermes did not report what this call returned.")).toHaveCount(0);
  });
});
