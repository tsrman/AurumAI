import { describe, expect, it } from "vitest";
import { copyTitle } from "@/lib/sharing-api";

const mark = (title: string) => `${title} (copy)`;

describe("copyTitle", () => {
  it("marks the source title", () => {
    expect(copyTitle("Plan", "New conversation", mark)).toBe("Plan (copy)");
    expect(copyTitle(null, "New conversation", mark)).toBe("New conversation (copy)");
  });

  it("stays within what the server accepts without splitting a character", () => {
    const title = copyTitle("😀".repeat(500), "x", mark);
    expect([...title]).toHaveLength(500);
    expect(title.endsWith("😀 (copy)")).toBe(true);
  });
});
