import { test, expect, type Browser, type Page } from "@playwright/test";
import { login } from "./helpers/auth";

/**
 * Participants in a shared conversation: a message refused while another is answered, a
 * participant whose access is withdrawn during their own turn, and a conversation whose
 * agent uses something not every member may read. Needs the test gateway of
 * docker-compose.e2e.yml started with TEST_GATEWAY_BARRIER_SECONDS=20, so that a message
 * carrying MULTI_AGENT_BARRIER:<key> stays unanswered for a while.
 */
const API = process.env.E2E_BUSINESS_BACKEND_URL || "http://localhost:8000";
const ADMIN_API = process.env.E2E_ADMIN_API_URL || "http://localhost:8001";
const ADMIN_UI = process.env.E2E_ADMIN_UI_URL || "http://localhost:3100";

const sidebar = (page: Page) => page.getByTestId("recent-conversations");
const answers = (page: Page) => page.getByTestId("assistant-message");

async function person(browser: Browser, name: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await login(page, name, name);
  return page;
}

/** A call to the business API with the page's own token; returns the status and the body. */
async function call(page: Page, method: string, path: string, body?: unknown, base = API) {
  return page.evaluate(
    async ({ base, method, path, body }) => {
      const headers: Record<string, string> = { Authorization: `Bearer ${window.keycloak?.token}` };
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(`${base}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      let json: unknown = null;
      try {
        json = JSON.parse(text);
      } catch {
        // A stream is read to its end and returned as text.
      }
      // The shape differs per route; the assertions name what they read.
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      return { status: response.status, json: json as any, text };
    },
    { base, method, path, body }
  );
}

async function me(page: Page): Promise<{ id: string; email: string; name: string }> {
  const { json } = await call(page, "GET", "/v1/auth/me");
  const data = json?.data as Record<string, string>;
  return { id: data.userId ?? data.user_id, email: data.email, name: data.fullName ?? data.full_name ?? data.email };
}

async function openShareDialog(page: Page, title: string) {
  const row = sidebar(page).getByRole("button", { name: `Open conversation ${title}` }).locator("..");
  await row.hover();
  await row.getByRole("button", { name: "Actions" }).click();
  await page.getByRole("menuitem", { name: "Share" }).click();
  return page.getByRole("dialog", { name: "Share the conversation" });
}

async function shareAsParticipant(owner: Page, title: string, email: string) {
  const dialog = await openShareDialog(owner, title);
  await dialog.getByRole("searchbox").fill(email.slice(0, 5));
  await dialog.getByRole("button", { name: /^Share with / }).filter({ hasText: email }).click();
  const role = dialog.getByRole("combobox", { name: /^Role of / });
  await role.selectOption({ label: "Participant" });
  await expect(role).toHaveValue("participant");
  await dialog.getByRole("button", { name: "Close" }).click();
}

async function removeAccess(owner: Page, title: string) {
  const dialog = await openShareDialog(owner, title);
  await dialog.getByRole("button", { name: /^Remove access for / }).click();
  await expect(dialog.getByText("Only you")).toBeVisible();
  await dialog.getByRole("button", { name: "Close" }).click();
}

async function cleanUp(page: Page, run: string) {
  const { json } = await call(page, "GET", "/v1/conversations?limit=100");
  for (const row of (json?.data ?? []) as { id: string; title: string }[]) {
    if (String(row.title).includes(run)) await call(page, "DELETE", `/v1/conversations/${row.id}`);
  }
}

async function adminPage(browser: Browser): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto(`${ADMIN_UI}/login`);
  await page.getByRole("button", { name: /sign in with keycloak/i }).click();
  await page.locator("#username").fill("admin");
  await page.locator("#password").fill("admin");
  await page.locator("#kc-login").click();
  await page.waitForURL(/\/admin\/users$/, { timeout: 30_000 });
  return page;
}

test.describe("Participants in a shared conversation", () => {
  test("refusal while busy, and access withdrawn during a participant's own turn", async ({ browser }) => {
    test.setTimeout(400_000);
    const run = `b${Date.now()}`;
    const title = `Busy ${run}`;
    const reader = await person(browser, "user2");
    const owner = await person(browser, "user");
    const crashes: string[] = [];
    for (const page of [owner, reader]) page.on("pageerror", (error) => crashes.push(error.message));

    try {
      const readerInfo = await me(reader);
      const ownerInfo = await me(owner);
      await owner.getByLabel("Message").fill(title);
      await owner.getByLabel("Send").click();
      await expect(answers(owner)).toHaveCount(1, { timeout: 90_000 });
      await shareAsParticipant(owner, title, readerInfo.email);

      await reader.getByRole("link", { name: "History" }).click();
      await reader.getByRole("link", { name: "Shared with me" }).click();
      await reader.getByRole("link", { name: new RegExp(title) }).click();
      await expect(reader.getByText(/· you can write$/)).toBeVisible();
      const conversationId = reader.url().split("/").pop() as string;
      const model = (await call(reader, "GET", `/v1/conversations/${conversationId}`)).json?.data.model as string;

      // The owner's message is being answered: the participant sees whose, and cannot write.
      await owner.getByLabel("Message").fill("MULTI_AGENT_BARRIER:owner-turn please wait");
      await owner.getByLabel("Send").click();
      await expect(reader.getByText(`${ownerInfo.name}'s message is being answered…`)).toBeVisible({ timeout: 30_000 });
      await expect(reader.getByLabel("Message")).toBeDisabled();
      // A message sent anyway is refused by the server.
      const refused = await call(reader, "POST", "/v1/chat/stream", {
        conversation_id: conversationId,
        messages: [{ role: "user", content: "me too" }],
        model,
      });
      expect(refused.status).toBe(409);
      await expect(answers(owner)).toHaveCount(2, { timeout: 90_000 });
      await expect(reader.getByLabel("Message")).toBeEnabled({ timeout: 30_000 });

      // The participant's own turn; the owner withdraws access while it runs.
      await reader.getByLabel("Message").fill("MULTI_AGENT_BARRIER:reader-turn my turn");
      await reader.getByLabel("Send").click();
      await expect(reader.getByText("Your message is being answered…")).toBeVisible({ timeout: 30_000 });
      await expect(reader.getByRole("button", { name: "Stop generating" })).toBeVisible();
      await removeAccess(owner, title);
      await expect(reader.getByText("This conversation is no longer shared with you.")).toBeVisible({ timeout: 30_000 });
      for (const request of [
        call(reader, "POST", `/v1/chat/${conversationId}/cancel`),
        call(reader, "GET", `/v1/conversations/${conversationId}/turns/active`),
        call(reader, "GET", `/v1/conversations/${conversationId}`),
      ]) {
        expect([403, 404]).toContain((await request).status);
      }
      // The turn of someone no longer taking part cannot store its answer. It does not hold
      // the conversation: the owner's next message closes it and is answered.
      await owner.getByLabel("Message").fill("Back to the owner");
      await owner.getByLabel("Send").click();
      await expect(answers(owner)).toHaveCount(3, { timeout: 90_000 });
      expect(crashes).toEqual([]);
    } finally {
      await cleanUp(owner, run);
      await cleanUp(reader, run);
    }
  });

  test("an agent that someone in the conversation may not use is refused", async ({ browser }) => {
    test.setTimeout(400_000);
    const run = `r${Date.now()}`;
    const title = `Rule ${run}`;
    const reader = await person(browser, "user2");
    const owner = await person(browser, "user");
    const admin = await adminPage(browser);
    const made: { kb?: string; agent?: string } = {};

    try {
      const readerInfo = await me(reader);
      const ownerInfo = await me(owner);
      const model = ((await call(owner, "GET", "/v1/models")).json?.data as { id: string }[])[0].id;
      const kb = await call(admin, "POST", "/v1/knowledge-bases", { name: `Private ${run}` }, ADMIN_API);
      expect(kb.status).toBeLessThan(300);
      made.kb = kb.json?.data.id;
      const agent = await call(
        admin,
        "POST",
        "/v1/agent-definitions",
        { name: `Agent ${run}`, modelId: model, systemPrompt: "Answer briefly.", knowledgeBaseIds: [made.kb] },
        ADMIN_API
      );
      expect(agent.status, agent.text).toBeLessThan(300);
      made.agent = agent.json?.data.id;
      const grant = (type: string, id: string, who: string) =>
        call(admin, "POST", "/v1/admin/authorization/grants", {
          resourceType: type, resourceId: id, principalType: "user", principalId: who, permission: "read",
        }, ADMIN_API);
      // The knowledge base is the owner's alone; both may use the agent itself.
      for (const result of [
        await grant("knowledge_base", made.kb as string, ownerInfo.id),
        await grant("agent_definition", made.agent as string, ownerInfo.id),
        await grant("agent_definition", made.agent as string, readerInfo.id),
      ]) expect(result.status).toBeLessThan(300);

      // Before it is shared, the owner uses the agent.
      const conversation = await call(owner, "POST", "/v1/conversations", { title, model });
      const conversationId = conversation.json?.data.id as string;
      const turn = (page: Page, text: string) =>
        call(page, "POST", "/v1/chat/stream", {
          conversation_id: conversationId,
          messages: [{ role: "user", content: text }],
          model,
          agentDefinitionId: made.agent,
        });
      expect((await turn(owner, "hello agent")).status).toBe(200);
      await owner.reload();
      await expect(owner.getByLabel("Message")).toBeVisible();
      await shareAsParticipant(owner, title, readerInfo.email);

      // Now the agent needs something the participant may not read.
      await reader.goto(`/shared/${conversationId}`);
      await expect(reader.getByText(/· you can write$/)).toBeVisible();
      await reader.getByLabel("Message").fill("can you answer me?");
      await reader.getByLabel("Send").click();
      await expect(reader.getByRole("alert").filter({ hasText: /cannot answer you/i })).toBeVisible();
      expect((await turn(owner, "and me?")).status).toBe(403);
    } finally {
      await cleanUp(owner, run);
      if (made.agent) await call(admin, "DELETE", `/v1/agent-definitions/${made.agent}`, undefined, ADMIN_API);
      if (made.kb) await call(admin, "DELETE", `/v1/knowledge-bases/${made.kb}`, undefined, ADMIN_API);
    }
  });
});
