"""Names of members of the organization, for showing who wrote or owns something."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.user import User
from src.schemas.conversation import PersonName


async def names_of(session: AsyncSession, org: UUID, ids: Iterable[UUID | None]) -> dict[UUID, PersonName]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = await session.execute(
        select(User.id, User.full_name, User.email).where(User.org_id == org, User.id.in_(wanted))
    )
    return {user: PersonName(id=str(user), name=name or email) for user, name, email in rows}
