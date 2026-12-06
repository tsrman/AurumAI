"""What the database holds about the sender of a turn and about participant shares."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_conversation_share_isolation import SHARE, _share, world  # noqa: F401

TURN = (
    "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,status,limits) "
    "VALUES(:t,:o,:c,:u,:a,'active','{}')"
)


async def test_a_sender_of_another_organization_is_refused(world) -> None:  # noqa: ANN001, F811
    sessions, home, away = world
    row = dict(t=uuid.uuid4(), o=home["org"], c=home["conversation"], u=home["owner"], a=away["owner"])

    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_interaction_turn_actor"):
            await s.execute(text(TURN), row)


async def test_a_share_may_name_a_participant_and_nothing_else(world) -> None:  # noqa: ANN001, F811
    sessions, home, _ = world

    async with sessions() as s:
        await s.execute(text(SHARE), _share(home, user=home["colleague"], role="participant"))
        await s.commit()
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="ck_conversation_share_role"):
            await s.execute(text(SHARE), _share(home, group=home["group"], role="manager"))


async def test_removing_a_sender_keeps_their_turn(world) -> None:  # noqa: ANN001, F811
    """An operator's removal of a user: the application itself does not delete users."""
    sessions, home, _ = world
    turn = uuid.uuid4()
    async with sessions() as s:
        await s.execute(
            text(TURN), dict(t=turn, o=home["org"], c=home["conversation"], u=home["owner"], a=home["colleague"])
        )
        await s.commit()

    async with sessions() as s:
        await s.execute(text("DELETE FROM users WHERE id=:u"), dict(u=home["colleague"]))
        await s.commit()

    async with sessions() as s:
        kept = (
            await s.execute(text("SELECT org_id,owner_id,actor_id,status FROM interaction_turns WHERE id=:t"), dict(t=turn))
        ).one()
    assert tuple(kept) == (home["org"], home["owner"], None, "active")
