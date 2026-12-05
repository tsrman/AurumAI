import { describe, it, expect, vi, beforeEach } from "vitest";
import { api } from "@/lib/api";
import { createFolder, fileConversation, updateFolder } from "@/lib/folders-api";
import { LocalizedError } from "@/lib/errors";

// The platform's error body, as business-backend's exception handlers write it.
function refusal(status: number, code: string, response?: Response) {
  const error = Object.assign(new Error("HTTP"), {
    response:
      response ?? new Response(JSON.stringify({ error: { code, message: "no" } }), { status }),
  });
  return { json: () => Promise.reject(error) } as unknown as ReturnType<typeof api.post>;
}

describe("folders-api", () => {
  beforeEach(() => vi.restoreAllMocks());

  it.each([
    ["folder_name_taken", 409, "folderNameTaken"],
    ["folder_limit", 409, "folderLimit"],
    ["folder_too_deep", 422, "folderTooDeep"],
  ])("explains %s in the user's language", async (code, status, key) => {
    vi.spyOn(api, "post").mockReturnValue(refusal(status, code));

    const failure = await createFolder({ name: "a", parentId: null }).catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(LocalizedError);
    expect((failure as LocalizedError).messageKey).toBe(key);
  });

  it("passes on an error it does not know", async () => {
    vi.spyOn(api, "patch").mockReturnValue(refusal(400, "VALIDATION_ERROR"));

    const failure = await updateFolder("f1", { name: "a" }).catch((e: unknown) => e);

    expect(failure).not.toBeInstanceOf(LocalizedError);
  });

  it("keeps the original error when the body cannot be read", async () => {
    const used = new Response("{}", { status: 409 });
    await used.text();
    vi.spyOn(api, "post").mockReturnValue(refusal(409, "", used));

    const failure = await createFolder({ name: "a", parentId: null }).catch((e: unknown) => e);

    expect((failure as Error).message).toBe("HTTP");
  });

  it("files a conversation, and takes it out with null", async () => {
    const put = vi.spyOn(api, "put").mockReturnValue({
      json: () => Promise.resolve({ data: { id: "c1" } }),
    } as unknown as ReturnType<typeof api.put>);

    await fileConversation("c1", null);

    expect(put).toHaveBeenCalledWith("conversations/c1/folder", { json: { folderId: null } });
  });
});
