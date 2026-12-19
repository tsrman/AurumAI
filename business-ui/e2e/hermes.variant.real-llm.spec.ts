import { createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext } from "@playwright/test";
import {
  ADMIN_UI_URL,
  BUSINESS_URL,
  adminApi,
  adminToken,
  ask as askWithin,
  chooseHermes,
  enableHermes,
  loginAt,
  section,
} from "./helpers/hermes";

/**
 * Which Hermes sandbox a member gets (smoke-test-hermes-ui.sh with
 * HERMES_E2E_REAL_LLM=true and HERMES_E2E_VARIANTS=true), with a real model: the
 * operator offers both images, and the member's right to the standard one
 * decides the sandbox of their next turn.
 *
 * Without the right the member's Hermes has no python3 (the model runs
 * `command -v python3` and reports it missing) and writes a random value to
 * /workspace; with the right the same conversation runs in the standard
 * sandbox, whose python3 hashes the file the minimal one wrote; withdrawing the
 * right returns it to the minimal sandbox, where the file is still there. Every
 * check rests on an effect the model cannot
 * produce without the tool. The organization's settings and capabilities are
 * restored. Opt-in with E2E_USE_REAL_LLM=true; the model (E2E_HERMES_MODEL)
 * needs native tool calling.
 */
const ENABLED = process.env.E2E_USE_REAL_LLM === "true";
const MODEL = process.env.E2E_HERMES_MODEL || "deepseek-flash-free";
const STANDARD = "hermes.sandbox.standard";
// A real model reasons over Hermes's large prompt, on top of the sandbox's start (and a switch's snapshot).
const TURN_TIMEOUT = 420_000;
const ask = (page: Parameters<typeof askWithin>[0], text: string, expected: string | RegExp) =>
  askWithin(page, text, expected, TURN_TIMEOUT);

// Playwright traces persist request headers, including Keycloak bearer tokens.
test.use({ trace: "off" });

type HermesSettings = { model: string | null; sandboxVariant: string | null; sandboxVariants: string[] };

test.describe("Hermes sandbox variants with a real model", () => {
  test.skip(!ENABLED, "E2E_USE_REAL_LLM is not set; test skipped");

  test(`the right to the standard sandbox decides the sandbox of the next turn on ${MODEL}`, async ({
    browser,
    request,
  }) => {
    test.setTimeout(1_800_000);
    let token = await adminToken(request);
    const restore = await enableHermes(request, token, MODEL);
    const nonce = randomBytes(8).toString("hex");
    // What the file holds, hashed: the model cannot answer with it without running a command on the file.
    const digest = createHash("sha256").update(`${nonce}\n`).digest("hex").slice(0, 16);
    const contexts: BrowserContext[] = [];

    const capabilities = async () =>
      (await adminApi<{ capabilities: string[] }>(
        request, token, "GET", "/v1/admin/authorization/capabilities/organization"
      )).capabilities;
    const setStandard = async (granted: boolean) => {
      token = await adminToken(request);
      const rest = (await capabilities()).filter((capability) => capability !== STANDARD);
      await adminApi(request, token, "PUT", "/v1/admin/authorization/capabilities/organization", {
        capabilities: granted ? [...rest, STANDARD] : rest,
      });
    };

    try {
      await adminApi(request, token, "PUT", "/v1/admin/settings/hermes", { model: MODEL, egressMode: "none" });
      const settings = await adminApi<HermesSettings>(request, token, "GET", "/v1/admin/settings/hermes");
      expect(settings.sandboxVariants, "the operator must offer both sandboxes").toEqual(
        expect.arrayContaining(["standard", "minimal"])
      );
      expect(settings.sandboxVariant, "the organization has chosen nothing").toBeNull();

      // The organization's choice is on the Models page only where there is something to choose.
      const adminContext = await browser.newContext();
      contexts.push(adminContext);
      const admin = await adminContext.newPage();
      await loginAt(admin, ADMIN_UI_URL, /\/admin\/users$/, "admin");
      await admin.goto(`${ADMIN_UI_URL}/admin/models`);
      await expect(section(admin, "Hermes Agent").getByLabel("Sandbox", { exact: true })).toBeVisible();

      const memberContext = await browser.newContext();
      contexts.push(memberContext);
      const member = await memberContext.newPage();
      await loginAt(member, BUSINESS_URL, /\/chat$/, "user");
      await chooseHermes(member);

      // No right: the minimal sandbox. It has no python3, and the value written here must survive the switches.
      await setStandard(false);
      await ask(
        member,
        "Run this exact command in your terminal and reply with only its output: " +
          "echo PYTHON:$(command -v python3 || echo MISSING)",
        /PYTHON:\s*MISSING/u
      );
      await ask(
        member,
        `Run this exact command in your terminal, then reply "saved": echo ${nonce} > /workspace/variant-marker.txt`,
        /saved/iu
      );

      // The right is given: the next turn is in the standard sandbox, from the same workspace.
      await setStandard(true);
      await ask(
        member,
        "Run this exact command in your terminal and reply with only its output: " +
          `python3 -c "import hashlib; print('PY' + hashlib.sha256(open('/workspace/variant-marker.txt','rb').read()).hexdigest()[:16])"`,
        `PY${digest}`
      );

      // The right is withdrawn: back in the minimal sandbox, with the value still there.
      await setStandard(false);
      await ask(
        member,
        "Run this exact command in your terminal and reply with only its output: " +
          "echo PYTHON:$(command -v python3 || echo MISSING); sha256sum /workspace/variant-marker.txt | cut -c1-16",
        new RegExp(`PYTHON:\\s*MISSING[\\s\\S]*${digest}`, "u")
      );
    } finally {
      for (const context of contexts) await context.close();
      await restore();
    }
  });
});
