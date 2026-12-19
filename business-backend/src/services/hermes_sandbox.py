"""Which sandbox variant a Hermes session runs in (docs/HERMES_AGENT.md).

The operator says which variants have an image (`HERMES_SANDBOX_VARIANTS`); the
organization chooses its own among them, an agent may lower that, and the
`hermes.sandbox.standard` capability keeps the standard variant from users who
lack it. Like the egress mode, a choice can only lower what the one above it
allows and is read live on every session, so a withdrawn right ends the
standard sandbox at the user's next turn. Nothing is silently widened: a
variant that is not offered, or a user who may have none of the offered ones,
is refused.
"""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.authorization_types import AuthorizationSubject
from src.core.capability_catalog import Capability
from src.core.config import settings
from src.models.organization_settings import OrganizationSettings
from src.services.authorization import authorization_service
from src.services.hermes_access import HermesAccessDenied

SandboxVariant = Literal["standard", "minimal"]
# From the one that can do least.
SANDBOX_VARIANTS: tuple[SandboxVariant, ...] = ("minimal", "standard")


class SandboxVariantNotOffered(Exception):
    pass


def offered_sandbox_variants() -> tuple[SandboxVariant, ...]:
    """The operator's variants, never empty: an unusable setting offers the standard one."""
    named = {part.strip() for part in settings.HERMES_SANDBOX_VARIANTS.split(",")}
    offered = tuple(variant for variant in SANDBOX_VARIANTS if variant in named)
    return offered or ("standard",)


def default_sandbox_variant() -> SandboxVariant:
    """What an organization that chose nothing gets: the standard one when it is offered."""
    return "standard" if "standard" in offered_sandbox_variants() else "minimal"


def _lowest(*variants: SandboxVariant) -> SandboxVariant:
    return min(variants, key=SANDBOX_VARIANTS.index)


async def organization_sandbox_variant(session: AsyncSession, org_id: UUID) -> SandboxVariant | None:
    """The organization's own choice, None while it chose none."""
    stored = await session.scalar(
        select(OrganizationSettings.hermes_sandbox_variant).where(OrganizationSettings.org_id == org_id)
    )
    return stored if stored in SANDBOX_VARIANTS else None


async def set_organization_sandbox_variant(
    session: AsyncSession, org_id: UUID, variant: SandboxVariant | None
) -> None:
    if variant is not None and variant not in offered_sandbox_variants():
        raise SandboxVariantNotOffered
    await session.execute(
        insert(OrganizationSettings)
        .values(org_id=org_id, hermes_sandbox_variant=variant)
        .on_conflict_do_update(
            index_elements=[OrganizationSettings.org_id], set_={"hermes_sandbox_variant": variant}
        )
    )


async def effective_sandbox_variant(
    session: AsyncSession,
    subject: AuthorizationSubject,
    agent_variant: str | None = None,
) -> SandboxVariant:
    """The variant for a session of this user, or HermesAccessDenied.

    The organization's variant (the default while it chose none), lowered by the
    agent's; the standard one then needs the capability, wherever the operator
    offers a variant to fall back to.
    """
    offered = offered_sandbox_variants()
    variant = await organization_sandbox_variant(session, subject.org_id) or default_sandbox_variant()
    if agent_variant in SANDBOX_VARIANTS:
        variant = _lowest(variant, agent_variant)
    if (
        variant == "standard"
        and len(offered) > 1
        and not await authorization_service.has_capability(
            session, subject, Capability.HERMES_SANDBOX_STANDARD
        )
    ):
        variant = "minimal"
    if variant not in offered:
        raise HermesAccessDenied("hermes_sandbox_variant_unavailable")
    return variant
