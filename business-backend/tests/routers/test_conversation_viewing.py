"""What someone a conversation is shared with may read, and that they may do nothing else."""

import json
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select, text

from src.core.capability_catalog import Capability
from src.models.conversation import Conversation
from src.models.conversation_file import ConversationFile
from src.models.conversation_image import ConversationImage
from src.models.message import Message
from src.models.conversation_share import ConversationShare
from src.routers import conversation_files, conversation_images, turns
from tests.sharing_support import ROUTERS, Team, conversation, grant, share


class Channel:
    """Stands for Redis, whose messages are only hints to look at the database again."""

    async def unsubscribe(self, _):  # noqa: ANN001, ANN202
        pass

    async def aclose(self):  # noqa: ANN202
        pass


async def _subscribe(_):  # noqa: ANN001, ANN202
    return Channel()


async def _quiet(*_, **__):  # noqa: ANN002, ANN003, ANN202
    return
    yield {}


@pytest.fixture
async def world(team: Team, monkeypatch):  # noqa: ANN001, ANN201
    """A conversation of the owner's with one finished turn, a picture and a file, filed in a
    folder and shared with the friend."""
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)

    async def stored(key, **_):  # noqa: ANN001, ANN003, ANN202
        return b"bytes of " + key.encode()

    monkeypatch.setattr(conversation_files.object_storage, "get_bytes", stored)
    monkeypatch.setattr(conversation_images.object_storage, "get_bytes", stored)
    monkeypatch.setattr(turns.event_bus, "subscribe_channel", _subscribe)
    monkeypatch.setattr(turns.event_bus, "listen", _quiet)
    conv = await conversation(team.owner, "Contract review")
    ids = {name: uuid.uuid4() for name in ("turn", "image", "draft_image", "file", "draft_file")}
    org, owner = team.org.id, team.owner.user.id
    for role, content, extra in (
        ("user", "What does clause 4 say?", {"image_ids": [str(ids["image"])]}),
        ("assistant", "Clause 4 limits liability.", {}),
    ):
        team.db.add(
            Message(
                org_id=org,
                conversation_id=uuid.UUID(conv),
                turn_id=ids["turn"],
                user_id=owner if role == "user" else None,
                role=role,
                content=content,
                tokens_in=100,
                tokens_out=20,
                cost_usd=1,
                extra=extra,
            )
        )
        await team.db.commit()
    for name, turn in (("image", ids["turn"]), ("draft_image", None)):
        team.db.add(
            ConversationImage(
                id=ids[name], org_id=org, conversation_id=uuid.UUID(conv), turn_id=turn,
                origin="uploaded", storage_key=f"k/{ids[name]}", content_type="image/png", size_bytes=3,
            )
        )
    for name, turn in (("file", ids["turn"]), ("draft_file", None)):
        team.db.add(
            ConversationFile(
                id=ids[name], org_id=org, conversation_id=uuid.UUID(conv), turn_id=turn,
                origin="uploaded", name="a.txt", storage_key=f"k/{ids[name]}", content_type="text/plain",
                size_bytes=3, sha256="0" * 64,
            )
        )
    await team.db.execute(
        text(
            "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,status,limits) "
            "VALUES(:t,:o,:c,:u,'completed','{}')"
        ),
        dict(t=ids["turn"], o=org, c=uuid.UUID(conv), u=owner),
    )
    await team.db.commit()
    folder = (await team.owner.http.post("/v1/conversation-folders", json={"name": "Legal"})).json()["data"]["id"]
    await team.owner.http.put(f"/v1/conversations/{conv}/folder", json={"folderId": folder})
    assert (await share(team.owner, conv, users=[team.friend.id], groups=[str(team.group.id)])).status_code == 200
    return team, conv, {name: str(value) for name, value in ids.items()}


def _reads(conv: str, ids: dict[str, str]) -> list[str]:
    base = f"/v1/conversations/{conv}"
    return [
        base,
        f"{base}/images/{ids['image']}/content",
        f"{base}/files/{ids['file']}/content",
        f"{base}/turns/active",
        f"{base}/turns/{ids['turn']}",
        f"{base}/turns/{ids['turn']}/events",
        f"{base}/turns/{ids['turn']}/sources",
        # A reader who did not send the turn gets an empty list, never the details.
        f"{base}/turns/{ids['turn']}/tool-details",
        f"{base}/questions",
    ]


async def test_a_viewer_reads_the_conversation_with_authors_and_without_the_owners_numbers(world) -> None:  # noqa: ANN001
    team, conv, _ = world

    got = (await team.friend.http.get(f"/v1/conversations/{conv}")).json()["data"]
    own = (await team.owner.http.get(f"/v1/conversations/{conv}")).json()["data"]

    assert got["access"] == "viewer" and own["access"] == "owner"
    assert got["owner"] == {"id": team.owner.id, "name": "Owner"}
    assert got["folderId"] is None and got["agentDefinitionId"] is None
    assert own["folderId"] is not None
    messages = got["messages"]["data"]
    assert [m["content"] for m in messages] == ["What does clause 4 say?", "Clause 4 limits liability."]
    assert [m["author"] for m in messages] == [{"id": team.owner.id, "name": "Owner"}, None]
    assert all(not {"tokensIn", "tokensOut", "costUsd"} & m.keys() for m in [*messages, *own["messages"]["data"]])
    assert "systemPrompt" not in json.dumps(got)


async def test_every_read_is_open_to_viewers_and_closed_to_everyone_else(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    for path in _reads(conv, ids):
        for viewer in (team.friend, team.member):
            got = await viewer.http.get(path)
            assert got.status_code == 200, (path, got.text)
        refused = await team.stranger.http.get(path)
        assert refused.status_code in (403, 404), (path, refused.status_code)


async def test_unsent_uploads_stay_the_owners(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    for kind, name in (("images", "draft_image"), ("files", "draft_file")):
        path = f"/v1/conversations/{conv}/{kind}/{ids[name]}/content"
        assert (await team.owner.http.get(path)).status_code == 200
        assert (await team.friend.http.get(path)).status_code == 404


async def test_a_viewer_only_ever_downloads_files(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    got = await team.friend.http.get(f"/v1/conversations/{conv}/files/{ids['file']}/content")

    assert got.headers["content-disposition"].startswith("attachment;")


async def test_a_conversation_being_archived_is_closed_to_viewers(world) -> None:  # noqa: ANN001
    team, conv, ids = world
    # The one session of these tests still carries the write fence of the owner's last
    # change; a real request starts with a session of its own.
    team.db.info.pop("conversation_fence", None)
    await team.db.execute(
        text("UPDATE conversation_identities SET lifecycle='archiving' WHERE id=:c"), dict(c=uuid.UUID(conv))
    )
    await team.db.commit()

    for path in _reads(conv, ids):
        refused = await team.friend.http.get(path)
        assert refused.status_code in (403, 404), (path, refused.status_code)
    assert (await team.friend.http.get("/v1/shared-conversations")).json()["data"] == []


async def test_a_revoked_share_closes_every_read(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    await share(team.owner, conv)

    for path in _reads(conv, ids):
        refused = await team.friend.http.get(path)
        assert refused.status_code in (403, 404), (path, refused.status_code)


async def test_an_open_event_stream_ends_when_the_share_is_revoked(world, monkeypatch) -> None:  # noqa: ANN001
    team, conv, ids = world
    await team.db.execute(
        text("UPDATE interaction_turns SET status='active' WHERE id=:t"), dict(t=ids["turn"])
    )
    await team.db.commit()

    async def listen(*_, **__):  # noqa: ANN002, ANN003, ANN202
        yield {"turn_id": ids["turn"]}
        await share(team.owner, conv)
        # The turn finishes after the revocation; the former viewer must not learn of it.
        await team.db.execute(
            text("UPDATE interaction_turns SET status='completed', version=2 WHERE id=:t"), dict(t=ids["turn"])
        )
        await team.db.commit()
        yield {"turn_id": ids["turn"]}

    @asynccontextmanager
    async def reload():  # noqa: ANN202
        yield team.db

    monkeypatch.setattr(turns.event_bus, "listen", listen)
    monkeypatch.setattr(turns, "async_session", reload)

    got = await team.friend.http.get(f"/v1/conversations/{conv}/turns/{ids['turn']}/events")

    assert got.status_code == 200
    assert '"active"' in got.text and '"completed"' not in got.text


async def test_a_session_token_cannot_read_a_shared_conversation(world) -> None:  # noqa: ANN001
    team, conv, _ = world

    team.friend.claims.update(type="session", conversation_id=conv)

    assert (await team.friend.http.get(f"/v1/conversations/{conv}")).status_code == 403


async def test_what_is_shared_with_me_is_listed(world) -> None:  # noqa: ANN001
    team, conv, _ = world
    second = await conversation(team.owner, "Budget")
    await share(team.owner, second, users=[team.friend.id])

    first = (await team.friend.http.get("/v1/shared-conversations?limit=1")).json()
    rest = (await team.friend.http.get(f"/v1/shared-conversations?limit=1&cursor={first['pagination']['cursor']}")).json()

    rows = first["data"] + rest["data"]
    assert sorted(r["title"] for r in rows) == ["Budget", "Contract review"]
    assert all(r["owner"] == {"id": team.owner.id, "name": "Owner"} and r["access"] == "viewer" for r in rows)
    assert all(r["folderId"] is None for r in rows) and rest["pagination"]["hasMore"] is False
    by_group = (await team.member.http.get("/v1/shared-conversations")).json()["data"]
    assert [r["id"] for r in by_group] == [conv]
    for person in (team.stranger, team.owner):
        assert (await person.http.get("/v1/shared-conversations")).json()["data"] == []

    await team.owner.http.delete(f"/v1/conversations/{second}")
    left = (await team.friend.http.get("/v1/shared-conversations")).json()["data"]
    assert [r["id"] for r in left] == [conv]


READS = {
    ("GET", "/conversations/{conversation_id}"),
    ("GET", "/conversations/{conversation_id}/images/{image_id}/content"),
    ("GET", "/conversations/{conversation_id}/files/{file_id}/content"),
    ("GET", "/conversations/{conversation_id}/turns/active"),
    ("GET", "/conversations/{conversation_id}/turns/{turn_id}"),
    ("GET", "/conversations/{conversation_id}/turns/{turn_id}/events"),
    ("GET", "/conversations/{conversation_id}/turns/{turn_id}/sources"),
    # Open to every reader and answered only for the person who sent the turn.
    ("GET", "/conversations/{conversation_id}/turns/{turn_id}/tool-details"),
    ("GET", "/conversations/{conversation_id}/turns/{turn_id}/tool-details/{call_id}"),
    ("GET", "/conversations/{conversation_id}/questions"),
}
UPLOAD = {"files": {"file": ("a.txt", b"x", "text/plain")}}
# Also open to a viewer, because what it writes is the viewer's own.
COPIES = {("POST", "/conversations/{conversation_id}/copy")}
# Everything else that names a conversation, with a body that would otherwise be accepted.
OWNER_ONLY = {
    ("POST", "/chat/{conversation_id}/cancel"): {},
    ("POST", "/conversations/{conversation_id}/messages"): {"json": {"role": "assistant", "content": "x", "turn_id": str(uuid.uuid4())}},
    ("PATCH", "/conversations/{conversation_id}/messages/{turn_id}/score"): {"json": {"score": 1}},
    ("PATCH", "/conversations/{conversation_id}"): {"json": {"title": "Mine now"}},
    ("DELETE", "/conversations/{conversation_id}"): {},
    ("PUT", "/conversations/{conversation_id}/folder"): {"json": {"folderId": None}},
    # Whoever else may take a conversation out of a space is a manager of that space, not a reader.
    ("PUT", "/conversations/{conversation_id}/space"): {"json": {"spaceId": str(uuid.uuid4())}},
    ("DELETE", "/conversations/{conversation_id}/space"): {},
    ("POST", "/conversations/{conversation_id}/attachments"): UPLOAD,
    ("POST", "/conversations/{conversation_id}/images"): UPLOAD,
    ("DELETE", "/conversations/{conversation_id}/images/{image_id}"): {},
    ("POST", "/conversations/{conversation_id}/files"): UPLOAD,
    ("DELETE", "/conversations/{conversation_id}/files/{file_id}"): {},
    ("POST", "/conversations/{conversation_id}/executions"): {"json": {"workflow_id": "w", "run_id": str(uuid.uuid4())}},
    ("POST", "/conversations/{conversation_id}/questions/{question_id}/answer"): {"json": {"idempotencyKey": str(uuid.uuid4()), "answer": {"text": "yes"}}},
    ("POST", "/conversations/{conversation_id}/turns/{turn_id}/cancel"): {},
    ("POST", "/conversations/{conversation_id}/previews/{preview_id}/ticket"): {},
    ("GET", "/conversations/{conversation_id}/shares"): {},
    ("PUT", "/conversations/{conversation_id}/shares"): {"json": {"userIds": [], "groupIds": []}},
    ("DELETE", "/conversations/{conversation_id}/shares/{share_id}"): {},
}


# Open to a participant too: they stop and answer what they sent, and nothing of anyone else's.
OF_THEIR_OWN_TURNS = {
    ("POST", "/chat/{conversation_id}/cancel"),
    ("POST", "/conversations/{conversation_id}/turns/{turn_id}/cancel"),
    ("POST", "/conversations/{conversation_id}/questions/{question_id}/answer"),
}


def test_every_route_that_names_a_conversation_is_classified() -> None:
    """A new route is owner-only until somebody decides here that viewers may use it."""
    from fastapi import FastAPI

    app = FastAPI()
    for module in ROUTERS:
        app.include_router(module.router)
    found = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if "{conversation_id}" in path
        for method in operations
    }
    assert found == READS | COPIES | OWNER_ONLY.keys()
    assert OF_THEIR_OWN_TURNS <= OWNER_ONLY.keys()


def test_no_router_with_a_conversation_route_is_left_out_of_that_list() -> None:
    from pathlib import Path
    import re

    declares = re.compile(r'@\w*router\.\w+\(\s*"[^"]*\{conversation_id\}')
    routers = Path(__file__).parents[2] / "src" / "routers"
    naming = {path.stem for path in routers.glob("*.py") if declares.search(path.read_text())}
    assert naming <= {module.__name__.rsplit(".", 1)[1] for module in ROUTERS}


@pytest.mark.parametrize("role", ["viewer", "participant"])
@pytest.mark.parametrize(("method", "path"), sorted(OWNER_ONLY))
async def test_a_viewer_can_change_nothing(world, method: str, path: str, role: str) -> None:  # noqa: ANN001
    team, conv, ids = world
    if role == "participant":
        # What a participant may do to someone else's turn is nothing either; see the
        # tests of participants for what they may do to their own.
        await share(team.owner, conv, users=[team.member.id], participants=[team.friend.id])
    url = "/v1" + path.format(
        conversation_id=conv, turn_id=ids["turn"], image_id=ids["draft_image"], file_id=ids["draft_file"],
        question_id=uuid.uuid4(), preview_id=uuid.uuid4(),
        share_id=await team.db.scalar(select(ConversationShare.id).where(ConversationShare.conversation_id == uuid.UUID(conv)).limit(1)),
    )

    refused = await team.friend.http.request(method, url, **OWNER_ONLY[(method, path)])

    # Stopping a turn nobody of theirs is running is a harmless nothing for a participant.
    nothing = (204,) if role == "participant" and path == "/chat/{conversation_id}/cancel" else ()
    assert refused.status_code in (403, 404, *nothing), (refused.status_code, refused.text)
    row = await team.db.scalar(select(Conversation).where(Conversation.id == uuid.UUID(conv)))
    await team.db.refresh(row)
    assert (row.title, row.status) == ("Contract review", "active")
    assert len((await team.owner.http.get(f"/v1/conversations/{conv}/shares")).json()["data"]) == 2


async def test_a_viewer_cannot_send_a_turn(world) -> None:  # noqa: ANN001
    team, conv, _ = world

    refused = await team.friend.http.post(
        "/v1/chat/stream",
        json={"conversation_id": conv, "model": "m", "messages": [{"role": "user", "content": "hi"}]},
    )

    assert refused.status_code == 403, refused.text
