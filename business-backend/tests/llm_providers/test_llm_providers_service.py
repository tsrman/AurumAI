"""Providers an organization adds, the settings of its models, and how a model is resolved."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.models.organization import Organization
from src.services import llm_providers as providers
from src.services.model_catalog import GatewayCatalogSnapshot, GatewayCatalogStatus


async def public(host: str) -> list[str]:
    return ["93.184.216.34"]


async def internal(host: str) -> list[str]:
    return ["10.0.0.7"]


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GATEWAY_API_KEY", "gateway-key")
    monkeypatch.setattr(settings, "LLM_GATEWAY_URL", "https://gateway.example")


@pytest.fixture
def no_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GATEWAY_API_KEY", "")
    monkeypatch.setattr(settings, "DEBUG", False)


async def _add(db: AsyncSession, org: Organization, slug: str = "router", key: str | None = "sk-1"):
    provider = await providers.create_provider(
        db, org.id, slug=slug, name="Router", base_url="https://api.router.example/v1/",
        api_key=key, resolve=public,
    )
    await db.commit()
    return provider


async def test_the_key_is_sealed_and_only_readable_through_the_service(
    db: AsyncSession, test_org: Organization
) -> None:
    provider = await _add(db, test_org)
    assert provider.base_url == "https://api.router.example/v1"
    assert provider.api_key_sealed and "sk-1" not in provider.api_key_sealed
    assert providers.provider_key(provider) == "sk-1"


async def test_an_internal_address_is_refused(db: AsyncSession, test_org: Organization) -> None:
    with pytest.raises(providers.ProviderError) as refused:
        await providers.create_provider(
            db, test_org.id, slug="lan", name="LAN", base_url="https://llm.lan/v1",
            api_key=None, resolve=internal,
        )
    assert refused.value.code == "provider_url_refused"


async def test_a_slug_is_taken_once(db: AsyncSession, test_org: Organization) -> None:
    await _add(db, test_org)
    with pytest.raises(providers.ProviderError) as taken:
        await _add(db, test_org)
    assert taken.value.code == "provider_slug_taken"


async def test_updating_keeps_the_key_unless_told_otherwise(
    db: AsyncSession, test_org: Organization
) -> None:
    provider = await _add(db, test_org)
    await providers.update_provider(db, test_org.id, provider.id, name="Renamed", resolve=public)
    assert providers.provider_key(provider) == "sk-1"
    await providers.update_provider(db, test_org.id, provider.id, api_key="sk-2", resolve=public)
    assert providers.provider_key(provider) == "sk-2"
    await providers.update_provider(db, test_org.id, provider.id, api_key=None, resolve=public)
    assert provider.api_key_sealed is None


async def test_a_model_of_the_environments_gateway_keeps_its_bare_id(
    db: AsyncSession, test_org: Organization, gateway: None
) -> None:
    resolved = await providers.resolve_model(db, test_org.id, "gpt-4o")
    assert (resolved.upstream_id, resolved.base_url, resolved.api_key, resolved.provider_slug) == (
        "gpt-4o", "https://gateway.example", "gateway-key", None,
    )


async def test_a_model_of_an_added_provider_goes_to_it_under_its_own_id(
    db: AsyncSession, test_org: Organization, gateway: None
) -> None:
    await _add(db, test_org)
    resolved = await providers.resolve_model(db, test_org.id, "router/openai/gpt-4o")
    assert (resolved.upstream_id, resolved.base_url, resolved.api_key, resolved.provider_slug) == (
        "openai/gpt-4o", "https://api.router.example/v1", "sk-1", "router",
    )


async def test_a_disabled_provider_is_not_used(
    db: AsyncSession, test_org: Organization, no_gateway: None
) -> None:
    provider = await _add(db, test_org)
    await providers.update_provider(db, test_org.id, provider.id, enabled=False, resolve=public)
    with pytest.raises(providers.ProviderError) as refused:
        await providers.resolve_model(db, test_org.id, "router/gpt-4o")
    assert refused.value.code == "no_provider_for_model"


async def test_without_the_environments_gateway_a_bare_id_has_no_provider(
    db: AsyncSession, test_org: Organization, no_gateway: None
) -> None:
    with pytest.raises(providers.ProviderError) as refused:
        await providers.resolve_model(db, test_org.id, "gpt-4o")
    assert refused.value.code == "no_provider_for_model"


async def test_a_hidden_model_is_refused_for_new_requests(
    db: AsyncSession, test_org: Organization, gateway: None
) -> None:
    await providers.update_model_settings(db, test_org.id, "gpt-4o", hidden=True)
    with pytest.raises(providers.ProviderError) as refused:
        await providers.resolve_model(db, test_org.id, "gpt-4o")
    assert refused.value.code == "model_hidden"
    await providers.update_model_settings(db, test_org.id, "gpt-4o", hidden=False)
    assert (await providers.resolve_model(db, test_org.id, "gpt-4o")).upstream_id == "gpt-4o"


async def test_model_parameters_fill_only_what_the_request_left_out(
    db: AsyncSession, test_org: Organization, gateway: None
) -> None:
    await providers.update_model_settings(
        db, test_org.id, "gpt-4o", top_p=0.5, max_tokens=300, reasoning_effort="low",
        system_prompt="  Answer briefly.  ",
    )
    resolved = await providers.resolve_model(db, test_org.id, "gpt-4o")
    body = providers.apply_model_settings(
        {"model": "gpt-4o", "max_tokens": 50, "messages": [{"role": "user", "content": "hi"}]},
        resolved,
    )
    assert (body["top_p"], body["max_tokens"], body["reasoning_effort"]) == (0.5, 50, "low")
    assert body["messages"][0] == {"role": "system", "content": "Answer briefly."}
    assert body["messages"][1]["content"] == "hi"


async def test_settings_can_be_cleared_with_none(db: AsyncSession, test_org: Organization) -> None:
    await providers.update_model_settings(db, test_org.id, "m", display_name="Fast", top_p=0.3)
    row = await providers.update_model_settings(db, test_org.id, "m", display_name=None)
    assert (row.display_name, row.top_p) == (None, 0.3)


async def test_the_catalog_joins_the_gateway_and_providers_and_hides(
    db: AsyncSession, test_org: Organization, gateway: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add(db, test_org)

    async def listed(provider, resolve=None):  # noqa: ANN001, ANN202
        return [{"id": "openai/gpt-4o"}, {"id": "mistral-small"}]

    monkeypatch.setattr(providers, "_provider_models", listed)
    await providers.update_model_settings(db, test_org.id, "gpt-4o", hidden=True)
    await providers.update_model_settings(db, test_org.id, "router/mistral-small", display_name="Small")
    default = GatewayCatalogSnapshot(
        GatewayCatalogStatus.AVAILABLE, ({"id": "gpt-4o"}, {"id": "claude"})
    )
    catalog = await providers.organization_catalog(db, test_org.id, default_snapshot=default)
    names = {m["id"]: m["display_name"] for m in catalog.snapshot.models}
    assert names == {"claude": None, "router/openai/gpt-4o": None, "router/mistral-small": "Small"}
    admin = await providers.organization_catalog(
        db, test_org.id, default_snapshot=default, include_hidden=True
    )
    assert {m["id"] for m in admin.snapshot.models if m["hidden"]} == {"gpt-4o"}


async def test_an_unreachable_provider_does_not_hide_the_others(
    db: AsyncSession, test_org: Organization, gateway: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add(db, test_org)

    async def down(provider, resolve=None):  # noqa: ANN001, ANN202
        raise OSError("down")

    monkeypatch.setattr(providers, "_provider_models", down)
    default = GatewayCatalogSnapshot(GatewayCatalogStatus.AVAILABLE, ({"id": "claude"},))
    catalog = await providers.organization_catalog(db, test_org.id, default_snapshot=default)
    assert [m["id"] for m in catalog.snapshot.models] == ["claude"]
    assert catalog.snapshot.status is GatewayCatalogStatus.AVAILABLE
    assert {(s.slug, s.status) for s in catalog.providers} == {
        (None, GatewayCatalogStatus.AVAILABLE), ("router", GatewayCatalogStatus.UNAVAILABLE),
    }


async def test_with_nothing_configured_the_platform_just_has_no_models(
    db: AsyncSession, test_org: Organization, no_gateway: None
) -> None:
    catalog = await providers.organization_catalog(db, test_org.id)
    assert catalog.snapshot.models == ()
    assert catalog.snapshot.status is GatewayCatalogStatus.AVAILABLE
    assert catalog.providers == ()
