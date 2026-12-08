"""Team spaces: who creates one, who sees it, and who belongs to it with which role."""

import httpx
import pytest
from sqlalchemy import select

from src.core.capability_catalog import Capability
from src.models.authorization_audit_event import AuthorizationAuditEvent
from tests.sharing_support import Person, Team, code, grant


@pytest.fixture
async def spaces(team: Team) -> Team:
    await grant(team.db, team.org, Capability.SPACES_CREATE)
    return team


async def _create(person: Person, name: str = "Analytics") -> httpx.Response:
    return await person.http.post("/v1/spaces", json={"name": name})


async def _space(person: Person, name: str = "Analytics") -> str:
    made = await _create(person, name)
    assert made.status_code == 201, made.text
    return str(made.json()["data"]["id"])


async def _members(
    person: Person,
    space: str,
    *,
    managers=(),
    participants=(),
    participant_groups=(),
    viewers=(),
    viewer_groups=(),
) -> httpx.Response:  # noqa: ANN001
    return await person.http.put(
        f"/v1/spaces/{space}/members",
        json={
            "managerUserIds": list(managers),
            "participantUserIds": list(participants),
            "participantGroupIds": list(participant_groups),
            "viewerUserIds": list(viewers),
            "viewerGroupIds": list(viewer_groups),
        },
    )


async def _listed(person: Person) -> list[dict]:
    got = await person.http.get("/v1/spaces")
    assert got.status_code == 200, got.text
    return got.json()["data"]


async def test_the_creator_manages_the_new_space(spaces: Team) -> None:
    made = await _create(spaces.owner)

    assert made.status_code == 201, made.text
    data = made.json()["data"]
    assert (data["name"], data["role"], data["memberCount"], data["conversationCount"]) == ("Analytics", "manager", 1, 0)
    assert [row["id"] for row in await _listed(spaces.owner)] == [data["id"]]
    members = (await spaces.owner.http.get(f"/v1/spaces/{data['id']}/members")).json()["data"]
    assert [(row["user"]["id"], row["role"]) for row in members] == [(spaces.owner.id, "manager")]


async def test_creating_needs_a_name(spaces: Team) -> None:
    await _create(spaces.owner)  # the capability is granted by the `spaces` fixture
    for name in ("", " ", "x" * 101):
        assert (await _create(spaces.owner, name)).status_code == 400
    assert (await spaces.owner.http.post("/v1/spaces", json={})).status_code == 400


async def test_without_the_capability_a_person_cannot_create(team: Team) -> None:
    refused = await _create(team.owner)

    assert refused.status_code == 403


async def test_a_space_is_invisible_to_people_who_are_not_in_it(spaces: Team) -> None:
    space = await _space(spaces.owner)

    for method, path in (("get", ""), ("patch", ""), ("delete", ""), ("get", "/members")):
        sent = await getattr(spaces.stranger.http, method)(f"/v1/spaces/{space}{path}", **({"json": {"name": "x"}} if method == "patch" else {}))
        assert (sent.status_code, code(sent)) == (404, "space_not_found"), (method, path)
    assert (await _members(spaces.stranger, space)).status_code == 404
    assert await _listed(spaces.stranger) == []


async def test_only_a_manager_renames_or_deletes(spaces: Team) -> None:
    space = await _space(spaces.owner)
    await _members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id], viewers=[spaces.member.id])

    for person in (spaces.friend, spaces.member):
        renamed = await person.http.patch(f"/v1/spaces/{space}", json={"name": "Mine"})
        assert (renamed.status_code, code(renamed)) == (403, "space_manager_only")
        assert (await person.http.delete(f"/v1/spaces/{space}")).status_code == 403
    renamed = await spaces.owner.http.patch(f"/v1/spaces/{space}", json={"name": "Renamed"})
    assert renamed.status_code == 200 and renamed.json()["data"]["name"] == "Renamed"
    assert (await spaces.owner.http.delete(f"/v1/spaces/{space}")).status_code == 204
    assert (await spaces.owner.http.get(f"/v1/spaces/{space}")).status_code == 404
    assert await _listed(spaces.friend) == []


async def test_creating_renaming_and_deleting_are_audited_without_content(spaces: Team) -> None:
    space = await _space(spaces.owner)
    await spaces.owner.http.patch(f"/v1/spaces/{space}", json={"name": "Renamed"})
    await spaces.owner.http.delete(f"/v1/spaces/{space}")

    events = (
        await spaces.db.scalars(select(AuthorizationAuditEvent).where(AuthorizationAuditEvent.resource_id == space))
    ).all()

    assert sorted(event.action for event in events) == ["space.create", "space.delete", "space.rename"]
    assert {(event.resource_type, str(event.actor_id)) for event in events} == {("space", spaces.owner.id)}
    rename = next(event for event in events if event.action == "space.rename")
    assert (rename.before_state, rename.after_state) == ([{"name": "Analytics"}], [{"name": "Renamed"}])


async def test_members_are_replaced_as_a_whole_with_a_role_each(spaces: Team) -> None:
    space = await _space(spaces.owner)

    set_ = await _members(
        spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id], viewer_groups=[str(spaces.group.id)]
    )

    assert set_.status_code == 200, set_.text
    rows = (await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"]
    assert set_.json()["data"] == rows
    assert [(row["user"]["id"], row["role"]) for row in rows if row["user"]] == [
        (spaces.friend.id, "participant"),
        (spaces.owner.id, "manager"),
    ]
    assert [(row["group"]["name"], row["role"]) for row in rows if row["group"]] == [("Analysts", "viewer")]
    assert (await _listed(spaces.owner))[0]["memberCount"] == 3
    await _members(spaces.owner, space, managers=[spaces.owner.id])
    assert len((await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"]) == 1
    assert await _listed(spaces.friend) == []


async def test_a_member_sees_the_space_with_the_strongest_role_their_names_give(spaces: Team) -> None:
    space = await _space(spaces.owner)
    await _members(
        spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.member.id], participant_groups=[str(spaces.group.id)]
    )

    seen = await _listed(spaces.member)

    assert [(row["id"], row["role"]) for row in seen] == [(space, "participant")]
    # Whoever is in the space reads its members, a viewer too.
    assert (await spaces.member.http.get(f"/v1/spaces/{space}/members")).status_code == 200
    # A group member leaving the group changes the role at the next request.
    from sqlalchemy import delete

    from src.models.user_group import UserGroup

    await spaces.db.execute(delete(UserGroup).where(UserGroup.user_id == spaces.member.user.id))
    await spaces.db.commit()
    assert [row["role"] for row in await _listed(spaces.member)] == ["viewer"]


async def test_only_a_manager_changes_the_members_and_a_viewer_may_leave(spaces: Team) -> None:
    space = await _space(spaces.owner)
    await _members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id], viewers=[spaces.member.id])
    rows = {row["user"]["id"]: row["id"] for row in (await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"]}

    refused = await _members(spaces.friend, space, managers=[spaces.friend.id])
    assert (refused.status_code, code(refused)) == (403, "space_manager_only")
    assert (await spaces.friend.http.delete(f"/v1/spaces/{space}/members/{rows[spaces.member.id]}")).status_code == 403
    assert (await spaces.member.http.delete(f"/v1/spaces/{space}/members/{rows[spaces.member.id]}")).status_code == 204
    assert await _listed(spaces.member) == []
    assert (await spaces.owner.http.delete(f"/v1/spaces/{space}/members/{rows[spaces.friend.id]}")).status_code == 204
    again = await spaces.owner.http.delete(f"/v1/spaces/{space}/members/{rows[spaces.friend.id]}")
    assert (again.status_code, code(again)) == (404, "space_member_not_found")


async def test_a_space_always_keeps_a_manager(spaces: Team) -> None:
    space = await _space(spaces.owner)
    mine = (await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"][0]["id"]

    for refused in (
        await _members(spaces.owner, space, participants=[spaces.friend.id]),
        await _members(spaces.owner, space),
        await spaces.owner.http.delete(f"/v1/spaces/{space}/members/{mine}"),
    ):
        assert (refused.status_code, code(refused)) == (422, "space_last_manager")
    # With a second manager the first may hand over and go.
    await _members(spaces.owner, space, managers=[spaces.owner.id, spaces.friend.id])
    assert (await spaces.owner.http.delete(f"/v1/spaces/{space}/members/{mine}")).status_code == 204
    assert [row["role"] for row in await _listed(spaces.friend)] == ["manager"]


async def test_a_member_has_one_role_and_must_belong_to_the_organization(spaces: Team) -> None:
    space = await _space(spaces.owner)

    twice = await _members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.owner.id])
    stranger = await _members(spaces.owner, space, managers=[spaces.owner.id], viewers=["00000000-0000-0000-0000-000000000001"])
    group = await _members(spaces.owner, space, managers=[spaces.owner.id], viewer_groups=["00000000-0000-0000-0000-000000000002"])

    assert (twice.status_code, code(twice)) == (422, "space_role_conflict")
    assert [(r.status_code, code(r)) for r in (stranger, group)] == [(404, "space_member_not_found")] * 2


async def test_a_space_holds_at_most_200_members(spaces: Team) -> None:
    space = await _space(spaces.owner)

    refused = await _members(spaces.owner, space, managers=[spaces.owner.id], viewers=[f"00000000-0000-0000-0000-{i:012d}" for i in range(200)])

    assert (refused.status_code, code(refused)) == (422, "space_member_limit")


async def test_changing_members_is_audited(spaces: Team) -> None:
    space = await _space(spaces.owner)
    await _members(spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.friend.id])
    await _members(spaces.owner, space, managers=[spaces.owner.id])

    events = (
        await spaces.db.scalars(
            select(AuthorizationAuditEvent).where(
                AuthorizationAuditEvent.resource_id == space, AuthorizationAuditEvent.action == "space.members"
            )
        )
    ).all()

    assert len(events) == 2
    added = next(event for event in events if any(item["principal_id"] == spaces.friend.id for item in event.after_state))
    assert {"principal_type": "user", "principal_id": spaces.friend.id, "role": "viewer"} in added.after_state


async def test_the_recipient_search_is_open_to_someone_who_may_create_spaces(spaces: Team) -> None:
    found = await spaces.owner.http.get("/v1/share-recipients", params={"search": "Friend"})

    assert found.status_code == 200
    assert [row["id"] for row in found.json()["data"]["users"]] == [spaces.friend.id]
