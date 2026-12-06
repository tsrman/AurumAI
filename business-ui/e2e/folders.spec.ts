import { test, expect, type Locator, type Page } from "@playwright/test";
import { login } from "./helpers/auth";

/** Folders against the real backend; only the model's answer is stubbed in the browser. */
const API = process.env.E2E_BUSINESS_BACKEND_URL || "http://localhost:8000";

const answer =
  `event: message-start\ndata: {}\n\n` +
  `event: content-delta\ndata: {"delta": "Noted"}\n\n` +
  `event: message-end\ndata: {"content": "Noted"}\n\n` +
  `event: done\ndata: {}\n\n`;

async function startConversation(page: Page, title: string) {
  // The sidebar and the chat header both offer it.
  await page.getByRole("button", { name: "New chat" }).first().click();
  await page.getByLabel("Message").fill(title);
  await page.getByLabel("Send").click();
  await expect(recent(page).getByRole("button", { name: `Open conversation ${title}` })).toBeVisible({
    timeout: 15_000,
  });
}

const sidebar = (page: Page) => page.getByRole("navigation", { name: "Main navigation" });
const recent = (page: Page) => page.getByTestId("recent-conversations");
const conversation = (scope: Page | Locator, title: string) =>
  scope.getByRole("button", { name: `Open conversation ${title}` });

/**
 * Drags as a person does: the drag starts on the source before anything scrolls. `dragTo`
 * scrolls the target into view between pressing the button and the first move, so in a short
 * sidebar whatever slid under the pointer would be dragged instead.
 */
async function drag(page: Page, source: Locator, target: Locator) {
  await source.hover();
  await page.mouse.down();
  const from = (await source.boundingBox())!;
  await page.mouse.move(from.x + from.width / 2 + 12, from.y + from.height / 2, { steps: 3 });
  // Twice: the first move enters the target, the second is the `dragover` that accepts a drop.
  await target.hover();
  await target.hover();
  await page.mouse.up();
}

async function folderMenu(page: Page, folder: string, item: string) {
  await sidebar(page).getByRole("button", { name: `Folder actions: ${folder}`, exact: true }).click();
  await page.getByRole("menuitem", { name: item, exact: true }).click();
}

async function nameFolder(page: Page, name: string) {
  const input = page.getByRole("textbox", { name: "Folder name" });
  await input.fill(name);
  await input.press("Enter");
}

/** Removes what the test made, so that reruns do not approach the folder limit. */
async function cleanUp(page: Page, run: string) {
  await page.evaluate(
    async ({ api, run }) => {
      const headers = { Authorization: `Bearer ${window.keycloak?.token}` };
      for (const path of ["conversation-folders", "conversations?limit=100"]) {
        const found = await (await fetch(`${api}/v1/${path}`, { headers })).json();
        for (const row of found.data) {
          if (!String(row.name ?? row.title).includes(run)) continue;
          await fetch(`${api}/v1/${path.split("?")[0]}/${row.id}`, { method: "DELETE", headers });
        }
      }
    },
    { api: API, run }
  );
}

test.describe("Conversation folders", () => {
  test("folders are made, filled by dragging and by menu, filtered and deleted", async ({ page }) => {
    test.setTimeout(120_000);
    const run = `f${Date.now()}`;
    const work = `Work ${run}`;
    const reports = `Reports ${run}`;
    const first = `First ${run}`;
    const second = `Second ${run}`;
    const crashes: string[] = [];
    page.on("pageerror", (error) => crashes.push(error.message));
    await page.route("**/v1/chat/stream", (route) =>
      route.fulfill({ status: 200, contentType: "text/event-stream", body: answer })
    );
    await login(page);

    try {
      await sidebar(page).getByRole("button", { name: "New folder" }).click();
      await nameFolder(page, work);
      await expect(sidebar(page).getByRole("button", { name: `Expand folder ${work}` })).toBeVisible();

      // A refusal from the real backend reaches the user in words.
      await sidebar(page).getByRole("button", { name: "New folder" }).click();
      await nameFolder(page, work.toUpperCase());
      await expect(page.getByText("A folder with this name already exists here")).toBeVisible();
      await page.getByRole("textbox", { name: "Folder name" }).press("Escape");

      await folderMenu(page, work, "New subfolder");
      await nameFolder(page, reports);
      await expect(sidebar(page).getByRole("button", { name: `Expand folder ${reports}` })).toBeVisible();

      await startConversation(page, first);
      await startConversation(page, second);

      const workRow = sidebar(page).locator('[data-testid^="folder-row-"]').filter({ hasText: work });
      await drag(page, conversation(recent(page), first), workRow);
      await expect(conversation(recent(page), first)).toHaveCount(0);
      await expect(conversation(sidebar(page), first)).toBeVisible();
      await expect(workRow.getByTitle("1 conversation")).toBeVisible();

      await recent(page)
        .locator("div.group", { has: conversation(page, second) })
        .getByRole("button", { name: "Actions", exact: true })
        .click();
      await page.getByRole("menuitem", { name: "Move to folder" }).click();
      await page.getByRole("dialog").getByRole("button", { name: reports }).click();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(conversation(recent(page), second)).toHaveCount(0);

      // What is open stays open, and the contents come back from the server.
      await page.reload();
      await expect(conversation(sidebar(page), first)).toBeVisible({ timeout: 15_000 });
      await sidebar(page).getByRole("button", { name: `Expand folder ${reports}` }).click();
      await expect(conversation(sidebar(page), second)).toBeVisible();

      await page.goto("/history");
      const main = page.locator("main");
      await expect(main.getByText(`Folder: ${work} / ${reports}`)).toBeVisible({ timeout: 15_000 });
      const filter = main.getByRole("combobox", { name: "Show" });
      await filter.selectOption({ label: work });
      await expect(conversation(main, first)).toBeVisible();
      await expect(conversation(main, second)).toHaveCount(0);
      await filter.selectOption({ label: "No folder" });
      await expect(conversation(main, first)).toHaveCount(0);
      await expect(conversation(main, second)).toHaveCount(0);

      await page.goto("/chat");
      // Onto the heading: the middle of a long list may lie outside the scrolled area.
      await drag(page, conversation(sidebar(page), first), recent(page).getByText("HISTORY", { exact: true }));
      await expect(conversation(recent(page), first)).toBeVisible();

      await drag(page, conversation(recent(page), first), workRow);
      await expect(conversation(recent(page), first)).toHaveCount(0);
      await folderMenu(page, work, "Delete folder");
      const confirm = page.getByRole("alertdialog");
      await expect(confirm).toContainText("and its subfolders will be deleted");
      await confirm.getByRole("button", { name: "Delete folder" }).click();
      await expect(conversation(recent(page), first)).toBeVisible();
      await expect(conversation(recent(page), second)).toBeVisible();
      await expect(sidebar(page).getByText(work)).toHaveCount(0);

      expect(crashes).toEqual([]);
    } finally {
      await cleanUp(page, run);
    }
  });
});
