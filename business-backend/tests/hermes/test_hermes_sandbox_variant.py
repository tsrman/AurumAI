"""Which sandbox variant a Hermes session runs in: the operator's offer, the organization's
choice, an agent lowering it, and the right to the standard one, read live."""

import pytest

from src.core.capability_catalog import Capability
from src.core.config import settings
from src.services.hermes_sandbox import set_organization_sandbox_variant
from tests.hermes.test_hermes_agent_settings import _agent


@pytest.fixture
def both_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "standard,minimal")


async def _choose(env, variant: str | None) -> None:  # noqa: ANN001
    async with env.sessions() as session:
        session.info["org_id"] = str(env.org_id)
        await set_organization_sandbox_variant(session, env.org_id, variant)  # type: ignore[arg-type]
        await session.commit()


async def _current(env) -> dict:  # noqa: ANN001
    response = await env.internal("GET", "/sessions/current")
    assert response.status_code == 200, response.text
    return response.json()


async def test_with_one_variant_offered_nobody_needs_a_right_to_it(hermes_env) -> None:
    opened = await hermes_env.open_session()

    assert opened["sandboxVariant"] == "standard"
    assert (await _current(hermes_env))["sandboxVariant"] == "standard"


async def test_where_both_are_offered_the_standard_one_needs_its_capability(hermes_env, both_offered) -> None:
    without = await hermes_env.open_session()
    await hermes_env.grant(Capability.HERMES_SANDBOX_STANDARD)
    with_right = await _current(hermes_env)

    assert without["sandboxVariant"] == "minimal"
    assert with_right["sandboxVariant"] == "standard"


async def test_a_right_withdrawn_takes_the_standard_variant_at_the_next_look(hermes_env, both_offered) -> None:
    await hermes_env.grant(Capability.HERMES_SANDBOX_STANDARD)
    opened = await hermes_env.open_session()
    await hermes_env.revoke(Capability.HERMES_SANDBOX_STANDARD)

    assert opened["sandboxVariant"] == "standard"
    assert (await _current(hermes_env))["sandboxVariant"] == "minimal"


async def test_an_organization_may_choose_the_minimal_variant_for_everyone(hermes_env, both_offered) -> None:
    await hermes_env.grant(Capability.HERMES_SANDBOX_STANDARD)
    await _choose(hermes_env, "minimal")

    assert (await hermes_env.open_session())["sandboxVariant"] == "minimal"

    await _choose(hermes_env, None)
    assert (await _current(hermes_env))["sandboxVariant"] == "standard"


async def test_an_agent_lowers_the_organizations_variant_and_never_raises_it(hermes_env, both_offered) -> None:
    await hermes_env.grant(Capability.HERMES_SANDBOX_STANDARD)
    await _agent(hermes_env, hermes_sandbox_variant="minimal")
    assert (await hermes_env.open_session())["sandboxVariant"] == "minimal"

    await _choose(hermes_env, "minimal")
    async with hermes_env.sessions() as db:
        from sqlalchemy import update

        from src.models.agent_definition import AgentDefinition

        await db.execute(update(AgentDefinition).values(hermes_sandbox_variant="standard"))
        await db.commit()
    assert (await _current(hermes_env))["sandboxVariant"] == "minimal"


async def test_a_variant_the_operator_no_longer_offers_is_refused_never_widened(hermes_env, monkeypatch) -> None:
    await hermes_env.grant(Capability.HERMES_SANDBOX_STANDARD)
    monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "standard,minimal")
    await _choose(hermes_env, "minimal")
    monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "standard")

    refused = await hermes_env.internal("POST", "/sessions")

    assert refused.status_code == 403
    assert "hermes_sandbox_variant_unavailable" in refused.text


async def test_with_only_the_minimal_image_it_is_the_default(hermes_env, monkeypatch) -> None:
    monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "minimal")

    assert (await hermes_env.open_session())["sandboxVariant"] == "minimal"


async def test_the_capability_is_in_the_catalog_and_the_setting_falls_back_to_standard(monkeypatch) -> None:
    from src.services.hermes_sandbox import offered_sandbox_variants

    for value, expected in (("", ("standard",)), ("nonsense", ("standard",)), ("minimal, standard", ("minimal", "standard"))):
        monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", value)
        assert offered_sandbox_variants() == expected
