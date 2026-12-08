import { describe, expect, it } from "vitest";
import { mayPutIn, membersOf, type SpaceMember } from "./spaces-api";

const person = (id: string) => ({ id, name: id, email: `${id}@example.com` });
const row = (id: string, role: SpaceMember["role"], who: Pick<SpaceMember, "user" | "group">): SpaceMember => ({
  id: `m-${id}`,
  role,
  createdAt: "2026-12-08T10:00:00Z",
  ...who,
});

describe("membersOf", () => {
  it("turns the listed members back into the whole set the server takes", () => {
    const members = [
      row("a", "manager", { user: person("a"), group: null }),
      row("b", "participant", { user: person("b"), group: null }),
      row("g", "participant", { user: null, group: { id: "g", name: "Analysts" } }),
      row("c", "viewer", { user: person("c"), group: null }),
      row("h", "viewer", { user: null, group: { id: "h", name: "Guests" } }),
    ];

    expect(membersOf(members)).toEqual({
      managerUserIds: ["a"],
      participantUserIds: ["b"],
      participantGroupIds: ["g"],
      viewerUserIds: ["c"],
      viewerGroupIds: ["h"],
    });
  });

  it("is empty for a space nobody has been listed in", () => {
    expect(Object.values(membersOf([])).every((ids) => ids.length === 0)).toBe(true);
  });
});

describe("mayPutIn", () => {
  it("is for managers and participants, not for readers", () => {
    expect(["manager", "participant", "viewer"].map((role) => mayPutIn(role as SpaceMember["role"]))).toEqual([
      true,
      true,
      false,
    ]);
  });
});
