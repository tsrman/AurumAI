import { test, expect, type Browser, type Page } from "@playwright/test";
import { login } from "./helpers/auth";

/**
 * Sharing a conversation between two people of the development realm, against a real
 * backend that answers (the test gateway of docker-compose.e2e.yml, or a real one).
 */
const API = process.env.E2E_BUSINESS_BACKEND_URL || "http://localhost:8000";
const ADMIN_UI = process.env.E2E_ADMIN_UI_URL || "http://localhost:3100";

const sidebar = (page: Page) => page.getByTestId("recent-conversations");
const answers = (page: Page) => page.getByTestId("assistant-message");

async function person(browser: Browser, name: string): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await login(page, name, name);
  return page;
}

async function say(page: Page, text: string, expected: number) {
  await page.getByLabel("Message").fill(text);
  await page.getByLabel("Send").click();
  await expect(answers(page)).toHaveCount(expected, { timeout: 90_000 });
  await expect(page.getByLabel("Stop")).toBeHidden({ timeout: 90_000 });
}

async function openShareDialog(page: Page, title: string) {
  const row = sidebar(page)
    .getByRole("button", { name: `Open conversation ${title}` })
    .locator("..");
  await row.hover();
  await row.getByRole("button", { name: "Actions" }).click();
  await page.getByRole("menuitem", { name: "Share" }).click();
  return page.getByRole("dialog", { name: "Share the conversation" });
}

async function shareWith(page: Page, title: string, email: string, role: "Viewer" | "Participant" = "Viewer") {
  const dialog = await openShareDialog(page, title);
  await dialog.getByRole("searchbox").fill(email.slice(0, 5));
  await dialog.getByRole("button", { name: /^Share with / }).filter({ hasText: email }).click();
  await expect(dialog.getByRole("button", { name: /^Remove access for / })).toHaveCount(1);
  if (role === "Participant") {
    await dialog.getByRole("combobox", { name: /^Role of / }).selectOption({ label: "Participant" });
    await expect(dialog.getByRole("combobox", { name: /^Role of / })).toHaveValue("participant");
  }
  await dialog.getByRole("button", { name: "Close" }).click();
}

async function emailOf(page: Page): Promise<string> {
  return page.evaluate(async (api) => {
    const headers = { Authorization: `Bearer ${window.keycloak?.token}` };
    return (await (await fetch(`${api}/v1/auth/me`, { headers })).json()).data.email;
  }, API);
}

/** Deletes what the test made. */
async function cleanUp(page: Page, run: string) {
  await page.evaluate(
    async ({ api, run }) => {
      const headers = { Authorization: `Bearer ${window.keycloak?.token}` };
      const found = await (await fetch(`${api}/v1/conversations?limit=100`, { headers })).json();
      for (const row of found.data) {
        if (String(row.title).includes(run)) {
          await fetch(`${api}/v1/conversations/${row.id}`, { method: "DELETE", headers });
        }
      }
    },
    { api: API, run }
  );
}

test.describe("Sharing a conversation", () => {
  test("share, read along, continue in a copy, revoke", async ({ browser }) => {
    test.setTimeout(300_000);
    const run = `s${Date.now()}`;
    const title = `Plan ${run}`;
    const crashes: string[] = [];
    // The reader signs in first: only someone known to the platform can be found.
    const reader = await person(browser, "user2");
    const owner = await person(browser, "user");
    for (const page of [owner, reader]) page.on("pageerror", (error) => crashes.push(error.message));

    try {
      const readerEmail = await emailOf(reader);
      await say(owner, title, 1);
      await shareWith(owner, title, readerEmail);
      await expect(sidebar(owner).getByRole("img", { name: "Shared" })).toHaveCount(1);

      await reader.getByRole("link", { name: "History" }).click();
      await reader.getByRole("link", { name: "Shared with me" }).click();
      await reader.getByRole("link", { name: new RegExp(title) }).click();
      await expect(reader.getByText(/· read only$/)).toBeVisible();
      await expect(answers(reader)).toHaveCount(1);
      await expect(reader.getByLabel("Message")).toHaveCount(0);
      await expect(reader.getByRole("button", { name: "Regenerate" })).toHaveCount(0);
      const sharedAddress = reader.url();

      // A later message arrives without a reload.
      await say(owner, `Second ${run}`, 2);
      await expect(answers(reader)).toHaveCount(2, { timeout: 20_000 });

      await reader.getByRole("button", { name: "Continue in my copy" }).click();
      await reader.waitForURL(/\/chat$/);
      await expect(answers(reader)).toHaveCount(2);
      await expect(sidebar(reader).getByRole("button", { name: `Open conversation ${title} (copy)` })).toBeVisible();
      await say(reader, `Mine ${run}`, 3);
      // The copy is the reader's own: nothing of it reaches the owner.
      await expect(answers(owner)).toHaveCount(2);

      // An open view closes when access is taken away.
      await reader.goto(sharedAddress);
      await expect(answers(reader)).toHaveCount(2, { timeout: 30_000 });
      const dialog = await openShareDialog(owner, title);
      await dialog.getByRole("button", { name: /^Remove access for / }).click();
      await expect(dialog.getByText("Only you")).toBeVisible();
      await dialog.getByRole("button", { name: "Close" }).click();
      await expect(reader.getByText("This conversation is no longer shared with you.")).toBeVisible({
        timeout: 20_000,
      });
      await expect(answers(reader)).toHaveCount(0);

      // An administrator ends a share without seeing what it is about.
      await shareWith(owner, title, readerEmail);
      const context = await browser.newContext();
      const admin = await context.newPage();
      admin.on("pageerror", (error) => crashes.push(error.message));
      await admin.goto(`${ADMIN_UI}/login`);
      await admin.getByRole("button", { name: /sign in with keycloak/i }).click();
      await admin.locator("#username").fill("admin");
      await admin.locator("#password").fill("admin");
      await admin.locator("#kc-login").click();
      await admin.waitForURL(/\/admin\/users$/, { timeout: 30_000 });
      await admin.getByRole("link", { name: "Shared conversations" }).click();
      const row = admin.getByRole("row").filter({ hasText: readerEmail });
      await expect(row).toHaveCount(1);
      await expect(admin.getByText(title)).toHaveCount(0);
      await row.getByRole("button", { name: /^Revoke access of / }).click();
      await admin.getByRole("alertdialog").getByRole("button", { name: "Revoke" }).click();
      await expect(admin.getByText("No conversation is shared.")).toBeVisible();
      await reader.goto(sharedAddress);
      await expect(reader.getByText("This conversation is no longer shared with you.")).toBeVisible({
        timeout: 20_000,
      });

      expect(crashes).toEqual([]);
    } finally {
      await cleanUp(owner, run);
      await cleanUp(reader, run);
    }
  });

  test("a participant writes in the conversation and the owner follows", async ({ browser }) => {
    test.setTimeout(300_000);
    const run = `p${Date.now()}`;
    const title = `Joint ${run}`;
    const crashes: string[] = [];
    const reader = await person(browser, "user2");
    const owner = await person(browser, "user");
    for (const page of [owner, reader]) page.on("pageerror", (error) => crashes.push(error.message));

    try {
      const readerEmail = await emailOf(reader);
      await say(owner, title, 1);
      await shareWith(owner, title, readerEmail, "Participant");

      await reader.getByRole("link", { name: "History" }).click();
      await reader.getByRole("link", { name: "Shared with me" }).click();
      await reader.getByRole("link", { name: new RegExp(title) }).click();
      await expect(reader.getByText(/· you can write$/)).toBeVisible();
      await expect(answers(reader)).toHaveCount(1);
      // What a participant is not offered.
      await expect(reader.getByRole("button", { name: "Attach file" })).toHaveCount(0);
      await expect(reader.getByRole("button", { name: "Regenerate" })).toHaveCount(0);
      const sharedAddress = reader.url();

      await reader.getByLabel("Message").fill(`From the participant ${run}`);
      await reader.getByLabel("Send").click();
      await expect(answers(reader)).toHaveCount(2, { timeout: 90_000 });
      // The owner's open chat learns of the turn and shows its result without a reload.
      await expect(answers(owner)).toHaveCount(2, { timeout: 60_000 });
      await expect(owner.getByText(`From the participant ${run}`)).toBeVisible();

      // The owner writes on; the participant follows.
      await say(owner, `Owner again ${run}`, 3);
      await expect(answers(reader)).toHaveCount(3, { timeout: 30_000 });

      // Taking the role away closes the page.
      const dialog = await openShareDialog(owner, title);
      await dialog.getByRole("button", { name: /^Remove access for / }).click();
      await expect(dialog.getByText("Only you")).toBeVisible();
      await dialog.getByRole("button", { name: "Close" }).click();
      await expect(reader.getByText("This conversation is no longer shared with you.")).toBeVisible({
        timeout: 20_000,
      });
      await reader.goto(sharedAddress);
      await expect(reader.getByText("This conversation is no longer shared with you.")).toBeVisible({
        timeout: 20_000,
      });

      expect(crashes).toEqual([]);
    } finally {
      await cleanUp(owner, run);
      await cleanUp(reader, run);
    }
  });
});
