"""Who sent a turn, apart from who owns the conversation.

Nobody but an owner can start a turn through the API yet, so these turns name another actor
directly.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.core.authorization_types import AuthorizationSubject
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.interaction import InteractionTurn
from src.models.user import User
from src.schemas.interaction import AnswerRequest, QuestionCreateRequest, QuestionRequest, TurnLimits
from src.services.interaction import InteractionAccessDenied, InteractionConflict, InteractionNotFound
from tests.services.test_interaction_service import _registration, _service


async def _person(db, org_id) -> User:  # noqa: ANN001
    person = User(org_id=org_id, keycloak_id=str(uuid4()), email=f"{uuid4()}@test.invalid")
    db.add(person)
    await db.flush()
    return person


async def _without_sender(world, status: str) -> None:  # noqa: ANN001
    await world.db.execute(
        text("UPDATE interaction_turns SET actor_id = NULL, status = :s WHERE id = :t"),
        {"s": status, "t": world.turn.id},
    )
    await world.db.refresh(world.turn)


@pytest.fixture
async def shared_turn(db, test_org, test_user):
    """The owner's conversation with an active turn that a participant sent."""
    conversation = Conversation(org_id=test_org.id, user_id=test_user.id, model="provider/model", status="active")
    db.add(conversation)
    participant = await _person(db, test_org.id)
    turn = InteractionTurn(
        org_id=test_org.id,
        conversation_id=conversation.id,
        owner_id=test_user.id,
        actor_id=participant.id,
        limits=TurnLimits().model_dump(),
    )
    db.add(turn)
    db.add(
        ConversationShare(
            org_id=test_org.id, conversation_id=conversation.id, user_id=participant.id, role="participant"
        )
    )
    await db.flush()
    stranger = await _person(db, test_org.id)
    return SimpleNamespace(
        db=db,
        org=test_org.id,
        conversation=conversation,
        turn=turn,
        owner=AuthorizationSubject(test_user.id, test_org.id),
        participant=AuthorizationSubject(participant.id, test_org.id),
        stranger=AuthorizationSubject(stranger.id, test_org.id),
    )


async def _register(world, service, who):  # noqa: ANN001, ANN202
    return await service.register_execution(
        world.db, who, world.conversation.id, world.turn.id, _registration(world.conversation.id)
    )


async def _ask(world, service, execution_id, who):  # noqa: ANN001, ANN202
    return await service.create_question(
        world.db,
        who,
        world.conversation.id,
        execution_id,
        QuestionCreateRequest(invocation_id=uuid4(), question=QuestionRequest(text="City?")),
    )


async def test_a_new_turn_names_its_sender_even_when_that_is_the_owner(db, test_org, test_user) -> None:  # noqa: ANN001
    service, *_ = _service()
    conversation = Conversation(org_id=test_org.id, user_id=test_user.id, model="provider/model", status="active")
    db.add(conversation)
    await db.flush()

    turn = await service.begin_turn(
        db, AuthorizationSubject(test_user.id, test_org.id), conversation.id, uuid4(), None
    )
    await db.refresh(turn)

    assert (turn.owner_id, turn.actor_id) == (test_user.id, test_user.id)


async def test_only_the_sender_runs_the_turn_and_answers_its_questions(shared_turn) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()

    with pytest.raises(InteractionNotFound):
        await _register(world, service, world.owner)
    execution = await _register(world, service, world.participant)
    with pytest.raises(InteractionNotFound):
        await _ask(world, service, execution.id, world.owner)
    question = await _ask(world, service, execution.id, world.participant)

    answer = AnswerRequest(text="Oslo")
    for other in (world.owner, world.stranger):
        with pytest.raises(InteractionNotFound):
            await service.answer_question(world.db, other, world.conversation.id, question.question_id, uuid4(), answer)
    answered = await service.answer_question(
        world.db, world.participant, world.conversation.id, question.question_id, uuid4(), answer
    )
    assert answered.status == "answered"


async def test_a_participant_removed_from_the_conversation_cannot_answer_any_more(shared_turn) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()
    execution = await _register(world, service, world.participant)
    question = await _ask(world, service, execution.id, world.participant)
    await world.db.execute(text("DELETE FROM conversation_shares WHERE conversation_id=:c"), {"c": world.conversation.id})

    with pytest.raises(InteractionAccessDenied):
        await service.answer_question(
            world.db, world.participant, world.conversation.id, question.question_id, uuid4(), AnswerRequest(text="Oslo")
        )
    # Stopping their own turn stays possible: it only ends what they started.
    await service.cancel_turn(world.db, world.participant, world.conversation.id, world.turn.id)


async def test_only_the_sender_finishes_the_turn(shared_turn) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()
    finish = (world.conversation.id, world.turn.id)

    with pytest.raises(InteractionNotFound):
        await service.finish_turn(world.db, world.org, world.owner.user_id, *finish, status="completed")
    await service.finish_turn(world.db, world.org, world.participant.user_id, *finish, status="completed")

    await world.db.refresh(world.turn)
    assert world.turn.status == "completed"


@pytest.mark.parametrize("who", ["participant", "owner"])
async def test_the_sender_and_the_owner_may_cancel(shared_turn, who: str) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()

    with pytest.raises(InteractionNotFound):
        await service.cancel_turn(world.db, world.stranger, world.conversation.id, world.turn.id)
    await service.cancel_turn(world.db, getattr(world, who), world.conversation.id, world.turn.id)

    await world.db.refresh(world.turn)
    assert world.turn.status == "cancelled"


async def test_a_running_turn_without_a_sender_is_nobodys_to_run_but_the_owners_to_stop(shared_turn) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()
    await _without_sender(world, "active")

    with pytest.raises(InteractionNotFound):
        await _register(world, service, world.owner)
    cancelled = await service.cancel_active_turn(world.db, world.owner, world.conversation.id)

    assert cancelled is not None and cancelled[0] == world.turn.id


async def test_a_finished_turn_without_a_sender_counts_as_the_owners(shared_turn) -> None:  # noqa: ANN001
    """Turns from before the upgrade, and from older archives, name no sender."""
    world = shared_turn
    service, *_ = _service()
    await _without_sender(world, "completed")
    finish = (world.conversation.id, world.turn.id)

    await service.finish_turn(world.db, world.org, world.owner.user_id, *finish, status="completed")
    with pytest.raises(InteractionNotFound):
        await service.finish_turn(world.db, world.org, world.participant.user_id, *finish, status="completed")
    with pytest.raises(InteractionConflict):
        await service.finish_turn(world.db, world.org, world.owner.user_id, *finish, status="failed")


async def test_a_waiting_turn_names_the_sender_whose_runner_waits(shared_turn) -> None:  # noqa: ANN001
    world = shared_turn
    service, *_ = _service()
    execution = await _register(world, service, world.participant)
    await _ask(world, service, execution.id, world.participant)

    row = (
        await world.db.execute(
            text("SELECT owner_id, actor_id FROM public.protected_interaction_waits(:conv, 300)"),
            {"conv": world.conversation.id},
        )
    ).one()

    assert (row.owner_id, row.actor_id) == (world.owner.user_id, world.participant.user_id)
