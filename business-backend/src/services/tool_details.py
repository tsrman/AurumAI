"""Details of the tool calls of a turn: what was asked and what came back, for the turn's sender.

Everything is cleaned and cut to a bound on the way in, so a row holds only what may be shown.
A row is written while the turn runs, by the worker that holds the data, under the runner's
session token; it is read only by the person who sent the turn.
"""

import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.interaction import InteractionTurn
from src.models.turn_tool_detail import TurnToolDetail
from src.services.redaction import MAX_ARGUMENTS, MAX_OUTPUT, bound

logger = logging.getLogger(__name__)

# As many as the public stream shows cards for.
MAX_CALLS = 50


class ToolDetailError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ToolDetailWrite:
    tool: str
    status: str
    duration_ms: int | None = None
    arguments: str | None = None
    output: str | None = None


async def store(
    session: AsyncSession, org_id: UUID, user_id: UUID, conversation_id: UUID, turn_id: UUID, call_id: str,
    write: ToolDetailWrite,
) -> None:
    """The call's details, replacing an earlier write for the same call."""
    known = await session.scalar(
        select(TurnToolDetail.call_id).where(
            TurnToolDetail.org_id == org_id, TurnToolDetail.turn_id == turn_id, TurnToolDetail.call_id == call_id
        )
    )
    if known is None:
        count = await session.scalar(
            select(func.count()).select_from(TurnToolDetail).where(
                TurnToolDetail.org_id == org_id, TurnToolDetail.turn_id == turn_id
            )
        )
        if (count or 0) >= MAX_CALLS:
            raise ToolDetailError("hermes_details_limit")
    arguments, arguments_cut = bound(write.arguments, MAX_ARGUMENTS) if write.arguments else (None, False)
    output, output_cut = bound(write.output, MAX_OUTPUT) if write.output else (None, False)
    values = dict(
        org_id=org_id, turn_id=turn_id, call_id=call_id, conversation_id=conversation_id, user_id=user_id,
        tool=write.tool, status=write.status, duration_ms=write.duration_ms,
        arguments_text=arguments, output_text=output,
        arguments_truncated=arguments_cut, output_truncated=output_cut,
    )
    insertion = insert(TurnToolDetail).values(**values)
    await session.execute(
        insertion.on_conflict_do_update(
            index_elements=["org_id", "turn_id", "call_id"],
            set_={key: value for key, value in values.items() if key not in ("org_id", "turn_id", "call_id")},
        )
    )


async def note(
    session: AsyncSession, org_id: UUID, conversation_id: UUID, turn_id: UUID, call_id: str, write: ToolDetailWrite
) -> None:
    """Keep what a call that the backend itself runs (web, images) was asked, for the turn's sender.

    Best effort and in a transaction of its own: a card that cannot be opened must never fail the
    call. A turn without a recorded sender keeps nothing, as nobody could read it.
    """
    try:
        sender = await sender_of(session, org_id, conversation_id, turn_id)
        if sender is not None:
            await store(session, org_id, sender, conversation_id, turn_id, call_id, write)
        await session.commit()
    except (ToolDetailError, SQLAlchemyError) as exc:
        await session.rollback()
        logger.warning("tool call details not kept: %s", type(exc).__name__)


async def clear(session: AsyncSession, org_id: UUID, turn_id: UUID) -> None:
    """Everything written for the turn, when an attempt starts again."""
    await session.execute(
        delete(TurnToolDetail).where(TurnToolDetail.org_id == org_id, TurnToolDetail.turn_id == turn_id)
    )


async def sender_of(session: AsyncSession, org_id: UUID, conversation_id: UUID, turn_id: UUID) -> UUID | None:
    """Who sent the turn; none for a turn that ended before senders were recorded, and for a
    sender who has been removed."""
    return await session.scalar(
        select(InteractionTurn.actor_id).where(
            InteractionTurn.org_id == org_id,
            InteractionTurn.conversation_id == conversation_id,
            InteractionTurn.id == turn_id,
        )
    )


async def readable(
    session: AsyncSession, org_id: UUID, reader: UUID, conversation_id: UUID, turn_id: UUID
) -> bool:
    """Whether the reader sent the turn. The turn's recorded sender decides, not the row's user, so
    a turn without a sender, or one whose sender was removed, shows nobody anything."""
    return (await sender_of(session, org_id, conversation_id, turn_id)) == reader


async def listing(
    session: AsyncSession, org_id: UUID, conversation_id: UUID, turn_id: UUID
) -> list[TurnToolDetail]:
    rows = await session.scalars(
        select(TurnToolDetail)
        .where(
            TurnToolDetail.org_id == org_id,
            TurnToolDetail.conversation_id == conversation_id,
            TurnToolDetail.turn_id == turn_id,
        )
        .order_by(TurnToolDetail.created_at, TurnToolDetail.call_id)
    )
    return list(rows.all())


async def one(
    session: AsyncSession, org_id: UUID, conversation_id: UUID, turn_id: UUID, call_id: str
) -> TurnToolDetail | None:
    row: TurnToolDetail | None = await session.scalar(
        select(TurnToolDetail).where(
            TurnToolDetail.org_id == org_id,
            TurnToolDetail.conversation_id == conversation_id,
            TurnToolDetail.turn_id == turn_id,
            TurnToolDetail.call_id == call_id,
        )
    )
    return row
