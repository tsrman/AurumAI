"""Continuing a conversation in a private copy."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import delete, func, select, text

from src.core.auth import get_current_user
from src.core.capability_catalog import Capability
from src.core.config import settings
from src.models.access_grant import AccessGrant
from src.models.conversation import Conversation
from src.models.conversation_file import ConversationFile
from src.models.conversation_image import ConversationImage
from src.models.message import Message
from src.models.organization_capability import OrganizationCapability
from src.models.organization_settings import OrganizationSettings
from src.services import conversation_copy, file_uploads
from src.services.archive.storage import PLATFORM_IMAGE_KEY
from tests.sharing_support import Team, code, conversation, grant, share


class Objects:
    """Object storage as the copy uses it."""

    def __init__(self) -> None:
        self.held: dict[str, bytes] = {}
        self.fail_after: int | None = None
        self.on_copy = None

    async def copy(self, source: str, key: str) -> None:
        if self.fail_after is not None:
            if self.fail_after == 0:
                raise OSError("storage is gone")
            self.fail_after -= 1
        if self.on_copy is not None:
            hook, self.on_copy = self.on_copy, None
            await hook()
        self.held[key] = self.held[source]

    async def delete(self, key: str) -> None:
        self.held.pop(key, None)


async def allow_model(team: Team, model: str) -> None:
    team.db.add(
        AccessGrant(
            org_id=team.org.id,
            resource_type="model",
            resource_id=model,
            principal_type="organization",
            principal_id=team.org.id,
            permission="read",
            created_via="provisioning",
        )
    )
    await team.db.commit()


async def add_turn(
    team: Team, conv: str, question: str, answer: str, at: datetime, *, ask: dict | None = None, said: dict | None = None
) -> uuid.UUID:
    turn = uuid.uuid4()
    # As the platform writes them: the two halves come from different services, and the
    # answer's transaction may have begun before the question's.
    for role, content, extra, offset in (("assistant", answer, said, 0), ("user", question, ask, 1)):
        team.db.add(
            Message(
                org_id=team.org.id,
                conversation_id=uuid.UUID(conv),
                turn_id=turn,
                user_id=team.owner.user.id if role == "user" else None,
                role=role,
                content=content,
                model="m",
                tokens_in=100,
                tokens_out=20,
                cost_usd=1,
                feedback="up" if role == "assistant" else None,
                extra=extra or {},
                created_at=at + timedelta(milliseconds=offset),
            )
        )
    await team.db.commit()
    return turn


async def attach(team: Team, objects: Objects, conv: str, kind: str, turn: uuid.UUID | None, *, size: int = 3) -> str:
    row_id = uuid.uuid4()
    if kind == "image":
        key = f"conversation-images/{team.org.id}/{conv}/uploads/{row_id}.png"
        row = ConversationImage(
            id=row_id, org_id=team.org.id, conversation_id=uuid.UUID(conv), turn_id=turn, origin="uploaded",
            storage_key=key, content_type="image/png", size_bytes=size, width=1, height=1,
        )
    else:
        key = f"conversation-images/{team.org.id}/{conv}/files/uploads/{row_id}.txt"
        row = ConversationFile(
            id=row_id, org_id=team.org.id, conversation_id=uuid.UUID(conv), turn_id=turn, origin="uploaded",
            name="notes.txt", storage_key=key, content_type="text/plain", size_bytes=size, sha256="a" * 64,
        )
    objects.held[key] = f"bytes of {row_id}".encode()
    team.db.add(row)
    await team.db.commit()
    return str(row_id)


@pytest.fixture
def objects(monkeypatch) -> Objects:  # noqa: ANN001
    held = Objects()
    monkeypatch.setattr(conversation_copy, "object_storage", held)
    return held


@pytest.fixture
async def source(team: Team, objects: Objects):  # noqa: ANN201
    """A shared conversation of two turns with a picture and a file, and everything a copy
    must leave behind."""
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    await allow_model(team, "m")
    made = await team.owner.http.post(
        "/v1/conversations",
        json={"title": "Contract review", "model": "m", "system_prompt": "SECRET PROMPT", "metadata": {"kb": "x"}},
    )
    conv = str(made.json()["data"]["id"])
    row = await team.db.scalar(select(Conversation).where(Conversation.id == uuid.UUID(conv)))
    row.agent_definition_id = uuid.uuid4()
    row.temperature = 0.1
    await team.db.commit()
    now = datetime.now(UTC)
    first = uuid.uuid4()
    ids = {}
    ids["image"] = await attach(team, objects, conv, "image", None)
    ids["file"] = await attach(team, objects, conv, "file", None)
    ids["unsent"] = await attach(team, objects, conv, "file", None)
    first = await add_turn(
        team, conv, "What does clause 4 say?", "It limits liability.", now,
        ask={"image_ids": [ids["image"]], "files": [{"fileId": ids["file"], "name": "notes.txt", "contentType": "text/plain", "sizeBytes": 3}]},
        said={"previews": [{"previewId": str(uuid.uuid4()), "port": 8000}], "web_source_ids": [str(uuid.uuid4())], "faithfulness_score": 0.5},
    )
    await add_turn(team, conv, "And clause 5?", "Termination.", now + timedelta(seconds=1), said={"failed": True})
    for name, table in (("image", ConversationImage), ("file", ConversationFile)):
        held = await team.db.get(table, uuid.UUID(ids[name]))
        held.turn_id = first
    await team.db.commit()
    assert (await share(team.owner, conv, users=[team.friend.id])).status_code == 200
    return team, conv, ids


async def copy(person, conv: str):  # noqa: ANN001, ANN201
    return await person.http.post(f"/v1/conversations/{conv}/copy")


async def read(person, conv: str, limit: int = 200) -> list[dict]:  # noqa: ANN001
    got = await person.http.get(f"/v1/conversations/{conv}?limit={limit}")
    assert got.status_code == 200, got.text
    return got.json()["data"]["messages"]["data"]


async def counts(team: Team, objects: Objects) -> tuple[int, int, int]:
    rows = await team.db.scalar(select(func.count()).select_from(Conversation))
    messages = await team.db.scalar(select(func.count()).select_from(Message))
    return rows, messages, len(objects.held)


async def test_a_viewer_gets_a_private_conversation_with_the_same_content(source, objects: Objects) -> None:  # noqa: ANN001
    team, conv, ids = source
    friend = team.friend.user.id

    made = await copy(team.friend, conv)

    assert made.status_code == 201, made.text
    data = made.json()["data"]
    new = data["id"]
    assert (data["title"], data["model"], data["replacedModel"], data["copiedFrom"]) == ("Contract review (copy)", "m", None, conv)
    assert (data["folderId"], data["agentDefinitionId"]) == (None, None)
    row = await team.db.scalar(select(Conversation).where(Conversation.id == uuid.UUID(new)))
    assert (row.user_id, row.system_prompt, row.temperature, row.extra) == (friend, None, None, {"copied_from": conv})
    assert row.last_message_at is not None
    was, now = await read(team.owner, conv), await read(team.friend, new)
    assert [(m["role"], m["content"], m["author"]) for m in now] == [(m["role"], m["content"], m["author"]) for m in was]
    assert {m["id"] for m in now}.isdisjoint({m["id"] for m in was})
    assert {m["turnId"] for m in now}.isdisjoint({m["turnId"] for m in was})
    assert [m["turnId"] for m in now][0] == now[1]["turnId"] != now[2]["turnId"] == now[3]["turnId"]
    assert all(m["previews"] == [] and m["sourceIds"] == [] for m in now)
    assert now[1]["faithfulnessScore"] == 0.5 and now[3]["failed"] is True
    stored = (await team.db.scalars(select(Message).where(Message.conversation_id == uuid.UUID(new)))).all()
    # The owner's usage stays with the owner's messages.
    assert {(m.tokens_in, m.tokens_out, float(m.cost_usd)) for m in stored} == {(0, 0, 0.0)}
    assert {m.feedback for m in stored} == {None}
    # The owner does not see the copy.
    assert (await team.owner.http.get(f"/v1/conversations/{new}")).status_code == 403
    assert (await team.friend.http.get(f"/v1/conversations/{new}/shares")).json()["data"] == []


async def test_attachments_are_the_copys_own(source, objects: Objects, monkeypatch) -> None:  # noqa: ANN001
    team, conv, ids = source
    new = (await copy(team.friend, conv)).json()["data"]["id"]
    question = (await read(team.friend, new))[0]
    image, attached = question["imageIds"], question["files"]

    assert len(image) == 1 and image[0] != ids["image"]
    assert attached[0]["fileId"] != ids["file"] and attached[0]["name"] == "notes.txt"
    images = (await team.db.scalars(select(ConversationImage).where(ConversationImage.conversation_id == uuid.UUID(new)))).all()
    files = (await team.db.scalars(select(ConversationFile).where(ConversationFile.conversation_id == uuid.UUID(new)))).all()
    assert [str(f.id) for f in files] == [attached[0]["fileId"]], "an unsent upload stays the owner's"
    for row in (*images, *files):
        assert (row.origin, row.operation_id, row.execution_id) == ("uploaded", None, None)
        assert str(row.turn_id) == question["turnId"]
        assert PLATFORM_IMAGE_KEY.fullmatch(row.storage_key) and f"/{new}/" in row.storage_key and str(row.id) in row.storage_key
    assert (images[0].width, files[0].sha256, files[0].size_bytes) == (1, "a" * 64, 3)

    async def stored(key, **_):  # noqa: ANN001, ANN003, ANN202
        return objects.held[key]

    from src.routers import conversation_files, conversation_images

    monkeypatch.setattr(conversation_files.object_storage, "get_bytes", stored)
    monkeypatch.setattr(conversation_images.object_storage, "get_bytes", stored)
    # The copy needs nothing of the source any more.
    await share(team.owner, conv)
    await team.owner.http.delete(f"/v1/conversations/{conv}")
    for key in [k for k in objects.held if f"/{conv}/" in k]:
        del objects.held[key]
    for path, original in ((f"images/{image[0]}", ids["image"]), (f"files/{attached[0]['fileId']}", ids["file"])):
        got = await team.friend.http.get(f"/v1/conversations/{new}/{path}/content")
        assert got.status_code == 200 and got.content == f"bytes of {original}".encode()
    # Its files are the sandbox's inputs, as the copier's own uploads would be.
    inputs = await file_uploads.workspace_inputs(team.db, team.org.id, uuid.UUID(new))
    assert [(i["name"], i["fileId"]) for i in inputs] == [("notes.txt", attached[0]["fileId"])]


async def test_a_long_conversation_keeps_its_order(team: Team, objects: Objects) -> None:
    await grant(team.db, team.org)
    await allow_model(team, "m")
    conv = await conversation(team.owner)
    began = datetime.now(UTC)
    for number in range(300):
        # Turns written at the same instant fall back to the turn id for their order.
        await add_turn(team, conv, f"q{number}", f"a{number}", began + timedelta(seconds=number // 3))

    new = (await copy(team.owner, conv)).json()["data"]["id"]

    async def everything(of: str) -> list[str]:
        said, cursor = [], ""
        while True:
            page = (await team.owner.http.get(f"/v1/conversations/{of}?limit=200{cursor}")).json()["data"]["messages"]
            said += [m["content"] for m in page["data"]]
            if not page["pagination"]["hasMore"]:
                return said
            cursor = f"&cursor={page['pagination']['cursor']}"

    original = await everything(conv)
    assert len(original) == 600 and await everything(new) == original


async def test_a_copy_of_a_copy_names_its_own_source(source) -> None:  # noqa: ANN001
    team, conv, _ = source
    first = (await copy(team.friend, conv)).json()["data"]["id"]

    second = (await copy(team.friend, first)).json()["data"]

    assert (second["copiedFrom"], second["title"]) == (first, "Contract review (copy) (copy)")


async def test_who_may_not_copy(source, objects: Objects) -> None:  # noqa: ANN001
    team, conv, _ = source
    before = await counts(team, objects)

    assert (await copy(team.stranger, conv)).status_code == 403
    team.friend.claims.update(type="session", conversation_id=conv)
    assert (await copy(team.friend, conv)).status_code == 403
    team.friend.claims.clear()
    await team.db.execute(delete(OrganizationCapability).where(OrganizationCapability.capability == Capability.CHAT_SEND.value))
    await team.db.commit()
    assert (await copy(team.owner, conv)).status_code == 403
    assert (await copy(team.friend, conv)).status_code == 403

    assert await counts(team, objects) == before


async def test_a_runners_token_cannot_copy(source) -> None:  # noqa: ANN001
    team, conv, _ = source
    token = jwt.encode(
        {"sub": team.owner.id, "org_id": str(team.org.id), "type": "session", "conversation_id": conv,
         "exp": datetime.now(UTC) + timedelta(seconds=60)},
        settings.SECRET_KEY,
        algorithm="HS256",
    )
    team.owner.http._transport.app.dependency_overrides.pop(get_current_user)  # type: ignore[attr-defined]

    response = await team.owner.http.post(f"/v1/conversations/{conv}/copy", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401, response.text


async def test_a_deleted_or_archiving_source_is_not_copied(source, objects: Objects) -> None:  # noqa: ANN001
    team, conv, _ = source
    other = await conversation(team.owner)
    team.db.info.pop("conversation_fence", None)
    await team.db.execute(text("UPDATE conversation_identities SET lifecycle='archiving' WHERE id=:c"), dict(c=uuid.UUID(other)))
    await team.db.commit()
    assert (await copy(team.owner, other)).status_code == 404

    await team.owner.http.delete(f"/v1/conversations/{conv}")
    before = await counts(team, objects)
    assert (await copy(team.owner, conv)).status_code == 410
    assert (await copy(team.friend, conv)).status_code == 403
    assert await counts(team, objects) == before


async def test_a_model_the_copier_may_not_use_is_replaced_by_the_default(source) -> None:  # noqa: ANN001
    team, conv, _ = source
    await team.db.execute(delete(AccessGrant).where(AccessGrant.org_id == team.org.id))
    await team.db.commit()

    refused = await copy(team.friend, conv)
    assert refused.status_code == 409 and code(refused) == "copy_model_unavailable"
    team.db.add(OrganizationSettings(org_id=team.org.id, default_model="fallback"))
    await team.db.commit()
    assert code(await copy(team.friend, conv)) == "copy_model_unavailable"
    await allow_model(team, "fallback")

    made = (await copy(team.friend, conv)).json()["data"]

    assert (made["model"], made["replacedModel"]) == ("fallback", "m")


@pytest.mark.parametrize(
    ("module", "name", "value", "expected"),
    [
        (conversation_copy, "MAX_COPY_MESSAGES", 3, "copy_too_many_messages"),
        (conversation_copy, "MAX_COPY_BYTES", 5, "copy_too_large"),
        (conversation_copy, "MAX_COPY_FILES", 0, "copy_too_many_files"),
    ],
)
async def test_the_limits_are_checked_before_anything_is_written(
    source, objects: Objects, monkeypatch, module, name: str, value: int, expected: str  # noqa: ANN001
) -> None:
    team, conv, _ = source
    monkeypatch.setattr(module, name, value)
    before = await counts(team, objects)

    refused = await copy(team.friend, conv)

    assert refused.status_code == 422 and code(refused) == expected, refused.text
    assert await counts(team, objects) == before


def test_a_copy_holds_no_more_files_than_the_sandbox_takes() -> None:
    assert conversation_copy.MAX_COPY_FILES == file_uploads.MAX_UPLOADS_PER_CONVERSATION
    assert conversation_copy.MAX_COPY_BYTES <= file_uploads.MAX_UPLOAD_BYTES_PER_CONVERSATION
    assert conversation_copy.MAX_COPY_MESSAGES == 2000


async def test_a_storage_failure_leaves_nothing(source, objects: Objects) -> None:  # noqa: ANN001
    team, conv, _ = source
    before = await counts(team, objects)
    objects.fail_after = 1

    failed = await copy(team.friend, conv)

    assert failed.status_code == 502 and code(failed) == "copy_storage_failed"
    assert await counts(team, objects) == before


async def test_a_share_revoked_while_copying_ends_the_copy(source, objects: Objects) -> None:  # noqa: ANN001
    team, conv, _ = source
    before = await counts(team, objects)

    async def revoke() -> None:
        assert (await share(team.owner, conv)).status_code == 200

    objects.on_copy = revoke

    refused = await copy(team.friend, conv)

    assert refused.status_code == 404 and code(refused) == "copy_source_unavailable"
    assert await counts(team, objects) == before


async def test_a_failed_write_removes_the_copied_objects(source, objects: Objects, monkeypatch) -> None:  # noqa: ANN001
    team, conv, _ = source
    before = await counts(team, objects)

    def broken(*_args, **_kwargs):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("cannot build rows")

    monkeypatch.setattr(conversation_copy, "_message", broken)

    with pytest.raises(RuntimeError):
        await copy(team.friend, conv)

    assert await counts(team, objects) == before


@pytest.mark.parametrize("landed", [True, False])
async def test_an_unclear_commit_removes_objects_only_if_the_copy_did_not_land(
    source, objects: Objects, monkeypatch, landed: bool  # noqa: ANN001
) -> None:
    team, conv, _ = source
    before = await counts(team, objects)
    commit = conversation_copy._commit

    async def lost(session):  # noqa: ANN001, ANN202
        if landed:
            await commit(session)
        raise ConnectionError("the answer to COMMIT was lost")

    monkeypatch.setattr(conversation_copy, "_commit", lost)

    with pytest.raises(ConnectionError):
        await copy(team.friend, conv)

    after = await counts(team, objects)
    if landed:
        assert after == (before[0] + 1, before[1] + 4, before[2] + 2)
    else:
        assert after == before


async def test_nobody_else_writes_where_a_copy_came_from(source) -> None:  # noqa: ANN001
    team, conv, _ = source
    forged = {"metadata": {"copied_from": str(uuid.uuid4())}}

    assert (await team.friend.http.post("/v1/conversations", json={"model": "m", **forged})).status_code == 400
    new = (await copy(team.friend, conv)).json()["data"]["id"]
    assert (await team.friend.http.patch(f"/v1/conversations/{new}", json=forged)).status_code == 400
    assert (await team.friend.http.patch(f"/v1/conversations/{new}", json={"metadata": {"a": 1}})).status_code == 200
    row = await team.db.scalar(select(Conversation).where(Conversation.id == uuid.UUID(new)))
    await team.db.refresh(row)
    assert row.extra == {"a": 1, "copied_from": conv}


async def test_the_copier_may_name_the_copy(source) -> None:  # noqa: ANN001
    team, conv, _ = source

    named = await team.friend.http.post(f"/v1/conversations/{conv}/copy", json={"title": "My notes"})

    assert named.status_code == 201 and named.json()["data"]["title"] == "My notes", named.text
    for wrong in ({"title": ""}, {"title": "x" * 501}, {"model": "other"}):
        assert (await team.friend.http.post(f"/v1/conversations/{conv}/copy", json=wrong)).status_code == 400


async def test_a_question_still_being_answered_is_copied_without_a_turn(source) -> None:  # noqa: ANN001
    team, conv, _ = source
    turn = uuid.uuid4()
    team.db.add(
        Message(org_id=team.org.id, conversation_id=uuid.UUID(conv), turn_id=turn, user_id=team.owner.user.id,
                role="user", content="And clause 6?", created_at=datetime.now(UTC) + timedelta(seconds=5))
    )
    await team.db.execute(
        text("INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,status,limits) VALUES(:t,:o,:c,:u,'active','{}')"),
        dict(t=turn, o=team.org.id, c=uuid.UUID(conv), u=team.owner.user.id),
    )
    await team.db.commit()

    new = (await copy(team.friend, conv)).json()["data"]["id"]

    assert (await read(team.friend, new))[-1]["content"] == "And clause 6?"
    assert (await team.friend.http.get(f"/v1/conversations/{new}/turns/active")).json()["data"] is None
