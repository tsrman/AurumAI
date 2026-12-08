import { execFileSync } from "node:child_process";
import { test, expect, type Browser, type Page } from "@playwright/test";
import { login } from "./helpers/auth";

/**
 * Team spaces between three people of the development realm: `user` manages a space,
 * `user2` is in it through a group as a participant, `admin` is a viewer. Needs the test
 * gateway of docker-compose.e2e.yml and the Admin app. The last step simulates a manager
 * whose account was removed with a statement in the database, so it needs
 * E2E_POSTGRES_CONTAINER (and E2E_POSTGRES_USER, default postgres; E2E_POSTGRES_DB, default
 * aurum_ai); without it that step is skipped.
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

/** A call with the page's own token; returns the status and the body. */
async function call(page: Page, method: string, path: string, body?: unknown, base = API) {
  return page.evaluate(
    async ({ base, method, path, body }) => {
      // The scenario outlives a token.
      await window.keycloak?.updateToken(30);
      const headers: Record<string, string> = { Authorization: `Bearer ${window.keycloak?.token}` };
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(`${base}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(60_000),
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

async function say(page: Page, text: string, expected: number) {
  await page.getByLabel("Message").fill(text);
  await page.getByLabel("Send").click();
  await expect(answers(page)).toHaveCount(expected, { timeout: 90_000 });
  await expect(page.getByLabel("Stop")).toBeHidden({ timeout: 90_000 });
}

async function openActions(page: Page, title: string) {
  const row = sidebar(page).getByRole("button", { name: `Open conversation ${title}` }).locator("..");
  await row.hover();
  await row.getByRole("button", { name: "Actions" }).click();
}

/** The dialog of "Add to space", or "Space: name" once the conversation is in one. */
async function openSpaceDialog(page: Page, title: string) {
  await openActions(page, title);
  await page.getByRole("menuitem", { name: /^(Add to space|Space: )/ }).click();
  return page.getByRole("dialog", { name: "Add to a space" });
}

async function cleanUp(page: Page, run: string) {
  const { json } = await call(page, "GET", "/v1/conversations?limit=100");
  for (const row of (json?.data ?? []) as { id: string; title: string }[]) {
    if (String(row.title).includes(run)) await call(page, "DELETE", `/v1/conversations/${row.id}`);
  }
}

function sql(statement: string) {
  const container = process.env.E2E_POSTGRES_CONTAINER as string;
  execFileSync("docker", [
    "exec", container, "psql", "-U", process.env.E2E_POSTGRES_USER || "postgres",
    "-d", process.env.E2E_POSTGRES_DB || "aurum_ai", "-v", "ON_ERROR_STOP=1", "-c", statement,
  ]);
}

test.describe("Team spaces", () => {
  test("a space of three people: roles, a group, taking out, the rule, and an administrator's repair", async ({
    browser,
  }) => {
    test.setTimeout(300_000);
    const run = `sp${Date.now()}`;
    const spaceName = `Close ${run}`;
    const title = `Plan ${run}`;
    const crashes: string[] = [];
    const made: { group?: string; kb?: string; agent?: string; space?: string } = {};

    // Everyone signs in first: only someone known to the platform can be found.
    const member = await person(browser, "user2");
    const viewer = await person(browser, "admin");
    const owner = await person(browser, "user");
    const admin = await adminPage(browser);
    for (const page of [owner, member, viewer, admin]) page.on("pageerror", (error) => crashes.push(error.message));

    try {
      const memberInfo = await me(member);
      const viewerInfo = await me(viewer);
      const ownerInfo = await me(owner);

      // The organization of an existing installation does not have the capabilities yet.
      const held = ((await call(admin, "GET", "/v1/admin/authorization/capabilities/organization", undefined, ADMIN_API))
        .json?.data.capabilities ?? []) as string[];
      const wanted = Array.from(new Set([...held, "spaces.create", "conversations.share"]));
      if (wanted.length !== held.length) {
        const put = await call(admin, "PUT", "/v1/admin/authorization/capabilities/organization", { capabilities: wanted }, ADMIN_API);
        expect(put.status, put.text).toBe(200);
        for (const page of [owner, member, viewer]) await page.reload();
      }
      const group = await call(admin, "POST", "/v1/admin/groups", { name: `Closers ${run}` }, ADMIN_API);
      expect(group.status, group.text).toBeLessThan(300);
      made.group = group.json?.data.id as string;
      const joined = await call(admin, "POST", `/v1/admin/groups/${made.group}/members`, { userIds: [memberInfo.id] }, ADMIN_API);
      expect(joined.status, joined.text).toBeLessThan(300);

      // The manager creates the space and names its members.
      await owner.getByRole("link", { name: "Spaces" }).click();
      await owner.getByLabel("Name of the new space").fill(spaceName);
      await owner.getByRole("button", { name: "Create space" }).click();
      // Creating a space opens it.
      await owner.waitForURL(/\/spaces\/[0-9a-f-]{36}$/);
      await expect(owner.getByText("Your role: Manager")).toBeVisible();
      made.space = owner.url().split("/").pop() as string;

      await owner.getByLabel("Find people and groups").fill(viewerInfo.email.slice(0, 6));
      await owner.getByRole("button", { name: `Add ${viewerInfo.name}`, exact: true }).click();
      await expect(owner.getByRole("combobox", { name: /^Role of / })).toHaveCount(2);
      await owner.getByLabel("Find people and groups").fill(`Closers ${run}`);
      await owner.getByRole("button", { name: `Add Closers ${run}` }).click();
      const groupRole = owner.getByRole("combobox", { name: `Role of Closers ${run}` });
      await groupRole.selectOption({ label: "Participant" });
      await expect(groupRole).toHaveValue("participant");
      await expect(owner.getByRole("combobox", { name: /^Role of / })).toHaveCount(3);
      await expect(owner.getByText(/Everyone here reads every conversation/)).toBeVisible();

      // The owner puts a conversation in, after being told what that discloses.
      await owner.goto("/chat");
      await say(owner, title, 1);
      const dialog = await openSpaceDialog(owner, title);
      await expect(dialog.getByText(/Every member of the space will read this conversation/)).toBeVisible();
      await dialog.getByLabel("Space").selectOption({ label: spaceName });
      await dialog.getByRole("button", { name: "Add" }).click();
      await expect(owner.getByText(`In the space ${spaceName}`)).toBeVisible();
      await expect(sidebar(owner).getByRole("img", { name: "Shared" })).toHaveCount(1);
      const conversationId = (await call(owner, "GET", "/v1/conversations?limit=100")).json.data.find(
        (row: { title: string }) => row.title === title
      ).id as string;

      // A member through a group sees the space and its conversation, and may write in it.
      await member.getByRole("link", { name: "Spaces" }).click();
      await member.getByRole("link", { name: new RegExp(spaceName) }).click();
      await expect(member.getByText("Your role: Participant")).toBeVisible();
      await member.getByRole("link", { name: new RegExp(title) }).click();
      await expect(member.getByText(/· you can write$/)).toBeVisible();
      await expect(member.getByText(`In the space ${spaceName}`)).toBeVisible();
      await member.getByLabel("Message").fill(`From the participant ${run}`);
      await member.getByLabel("Send").click();
      await expect(answers(member)).toHaveCount(2, { timeout: 90_000 });
      await expect(answers(owner)).toHaveCount(2, { timeout: 60_000 });

      // A viewer reads and cannot write, in the interface or in the API.
      await viewer.goto(`/shared/${conversationId}`);
      await expect(viewer.getByText(/· read only$/)).toBeVisible();
      await expect(answers(viewer)).toHaveCount(2);
      await expect(viewer.getByLabel("Message")).toHaveCount(0);
      const refused = await call(viewer, "POST", "/v1/chat/stream", {
        conversation_id: conversationId,
        messages: [{ role: "user", content: "me too" }],
        model: (await call(viewer, "GET", `/v1/conversations/${conversationId}`)).json.data.model,
      });
      expect(refused.status).toBe(403);

      // Someone who leaves the group loses the space between two requests.
      await call(admin, "DELETE", `/v1/admin/groups/${made.group}/members/${memberInfo.id}`, undefined, ADMIN_API);
      expect([403, 404]).toContain((await call(member, "GET", `/v1/conversations/${conversationId}`)).status);
      await member.goto("/spaces");
      await expect(member.getByRole("heading", { name: "Spaces" })).toBeVisible();
      await expect(member.getByText("Loading...")).toHaveCount(0);
      await expect(member.getByRole("link", { name: new RegExp(spaceName) })).toHaveCount(0);
      await call(admin, "POST", `/v1/admin/groups/${made.group}/members`, { userIds: [memberInfo.id] }, ADMIN_API);
      expect((await call(member, "GET", `/v1/conversations/${conversationId}`)).status).toBe(200);

      // A conversation taken out of the space is no longer read through it.
      const again = await openSpaceDialog(owner, title);
      await again.getByRole("button", { name: "Take out of the space" }).click();
      await expect(owner.getByText(`In the space ${spaceName}`)).toHaveCount(0);
      expect([403, 404]).toContain((await call(member, "GET", `/v1/conversations/${conversationId}`)).status);
      expect([403, 404]).toContain((await call(viewer, "GET", `/v1/conversations/${conversationId}`)).status);
      await owner.goto(`/spaces/${made.space}`);
      await expect(owner.getByText(/No conversations yet/)).toBeVisible();

      // The permission rule counts every member of the space: an agent whose knowledge base
      // only the owner may read is refused once the conversation is back in the space.
      const model = ((await call(owner, "GET", "/v1/models")).json?.data as { id: string }[])[0].id;
      const kb = await call(admin, "POST", "/v1/knowledge-bases", { name: `Private ${run}` }, ADMIN_API);
      expect(kb.status, kb.text).toBeLessThan(300);
      made.kb = kb.json?.data.id as string;
      const agent = await call(
        admin,
        "POST",
        "/v1/agent-definitions",
        { name: `Agent ${run}`, modelId: model, systemPrompt: "Answer briefly.", knowledgeBaseIds: [made.kb] },
        ADMIN_API
      );
      expect(agent.status, agent.text).toBeLessThan(300);
      made.agent = agent.json?.data.id as string;
      const grant = (type: string, id: string, who: string) =>
        call(admin, "POST", "/v1/admin/authorization/grants", {
          resourceType: type, resourceId: id, principalType: "user", principalId: who, permission: "read",
        }, ADMIN_API);
      for (const result of [
        await grant("knowledge_base", made.kb, ownerInfo.id),
        await grant("agent_definition", made.agent, ownerInfo.id),
        await grant("agent_definition", made.agent, memberInfo.id),
      ]) expect(result.status).toBeLessThan(300);
      const ruled = await call(owner, "POST", "/v1/conversations", { title: `Rule ${run}`, model });
      const ruledId = ruled.json?.data.id as string;
      const turn = (page: Page, text: string) =>
        call(page, "POST", "/v1/chat/stream", {
          conversation_id: ruledId,
          messages: [{ role: "user", content: text }],
          model,
          agentDefinitionId: made.agent,
        });
      expect((await turn(owner, "hello agent")).status).toBe(200);
      const placed = await call(owner, "PUT", `/v1/conversations/${ruledId}/space`, { spaceId: made.space });
      expect(placed.status, placed.text).toBe(200);
      await member.goto(`/shared/${ruledId}`);
      await expect(member.getByText(/· you can write$/)).toBeVisible();
      await member.getByLabel("Message").fill("can you answer me?");
      await member.getByLabel("Send").click();
      await expect(member.getByRole("alert").filter({ hasText: /cannot answer you/i })).toBeVisible();
      expect((await turn(owner, "and me?")).status).toBe(403);

      // Its manager's account is gone: the administrator names a new one.
      if (process.env.E2E_POSTGRES_CONTAINER) {
        sql(`DELETE FROM space_members WHERE space_id = '${made.space}' AND role = 'manager'`);
        await admin.getByRole("link", { name: "Team spaces" }).click();
        const row = admin.getByRole("row").filter({ hasText: spaceName });
        await expect(row).toContainText("No manager");
        await expect(admin.getByText(title)).toHaveCount(0);
        await row.getByRole("button", { name: `Members of ${spaceName}` }).click();
        const members = admin.getByRole("dialog");
        await members.getByRole("searchbox").fill(memberInfo.email.slice(0, 6));
        await members.getByRole("button", { name: `Make ${memberInfo.name} a manager` }).click();
        await expect(members.getByRole("row").filter({ hasText: memberInfo.name })).toContainText("Manager");
        await members.getByRole("button", { name: "Close" }).first().click();
        await expect(row).not.toContainText("No manager");
        await member.goto("/spaces");
        await expect(member.getByRole("link", { name: new RegExp(spaceName) })).toContainText("Manager");
      }

      // The administrator deletes the space; the conversations stay with their owners.
      await admin.getByRole("link", { name: "Team spaces" }).click();
      await admin.getByRole("button", { name: `Delete ${spaceName}` }).click();
      await admin.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
      await expect(admin.getByRole("row").filter({ hasText: spaceName })).toHaveCount(0);
      made.space = undefined;
      expect((await call(owner, "GET", `/v1/conversations/${ruledId}`)).status).toBe(200);
      expect((await call(member, "GET", `/v1/conversations/${ruledId}`)).status).not.toBe(200);

      expect(crashes).toEqual([]);
    } finally {
      await cleanUp(owner, run);
      if (made.space) await call(admin, "DELETE", `/v1/admin/spaces/${made.space}`, undefined, ADMIN_API);
      if (made.agent) await call(admin, "DELETE", `/v1/agent-definitions/${made.agent}`, undefined, ADMIN_API);
      if (made.kb) await call(admin, "DELETE", `/v1/knowledge-bases/${made.kb}`, undefined, ADMIN_API);
      if (made.group) await call(admin, "DELETE", `/v1/admin/groups/${made.group}`, undefined, ADMIN_API);
    }
  });
});
