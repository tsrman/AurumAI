"""The Admin API for providers and model settings: an administrator's, and keyless."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user
from src.core.dependencies import get_org_db_session
from src.models.organization import Organization
from src.models.user import User
from src.routers import admin_llm_providers
from src.services import llm_providers


def _app(db: AsyncSession, org: Organization, user: User, role: str = "org_admin") -> FastAPI:
    app = FastAPI()
    app.include_router(admin_llm_providers.router, prefix="/v1/admin")

    async def session_override() -> AsyncIterator[AsyncSession]:
        yield db

    app.dependency_overrides[get_org_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: UserInfo(
        user_id=str(user.id), org_id=str(org.id), role=role
    )
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hosts ending in .lan resolve to a private address, every other one to a public one."""
    original = llm_providers._checked_url

    async def resolve(host: str) -> list[str]:
        return ["10.0.0.7"] if host.endswith(".lan") else ["93.184.216.34"]

    async def checked(url: str, _resolver: object = None) -> str:
        return await original(url, resolve)

    monkeypatch.setattr(llm_providers, "_checked_url", checked)


BODY = {"slug": "router", "name": "Router", "baseUrl": "https://api.router.example/v1", "apiKey": "sk-secret"}


async def test_a_provider_is_added_and_the_key_is_never_returned(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        created = await client.post("/v1/admin/llm-providers", json=BODY)
        listed = await client.get("/v1/admin/llm-providers")
    assert created.status_code == 201
    assert "sk-secret" not in created.text + listed.text
    [row] = listed.json()["data"]
    assert (row["slug"], row["hasApiKey"], row["enabled"]) == ("router", True, True)


async def test_an_address_in_the_internal_network_is_refused(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        refused = await client.post(
            "/v1/admin/llm-providers", json={**BODY, "baseUrl": "https://llm.lan/v1"}
        )
    assert refused.status_code == 422
    assert "provider_url_refused" in refused.text


async def test_a_second_provider_with_the_same_slug_conflicts(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        await client.post("/v1/admin/llm-providers", json=BODY)
        again = await client.post("/v1/admin/llm-providers", json=BODY)
    assert again.status_code == 409


async def test_a_key_can_be_kept_replaced_or_removed(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        provider_id = (await client.post("/v1/admin/llm-providers", json=BODY)).json()["data"]["id"]
        kept = await client.patch(f"/v1/admin/llm-providers/{provider_id}", json={"name": "Other"})
        removed = await client.patch(f"/v1/admin/llm-providers/{provider_id}", json={"apiKey": None})
    assert kept.json()["data"]["hasApiKey"] is True
    assert removed.json()["data"]["hasApiKey"] is False


async def test_a_provider_is_deleted(db: AsyncSession, test_org: Organization, test_user: User) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        provider_id = (await client.post("/v1/admin/llm-providers", json=BODY)).json()["data"]["id"]
        gone = await client.delete(f"/v1/admin/llm-providers/{provider_id}")
        missing = await client.delete(f"/v1/admin/llm-providers/{provider_id}")
    assert (gone.status_code, missing.status_code) == (204, 404)


async def test_model_settings_take_ids_with_slashes_and_hide_the_model(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        saved = await client.put(
            "/v1/admin/model-settings/router/openai/gpt-4o",
            json={"displayName": "GPT", "topP": 0.4, "hidden": True},
        )
        listed = await client.get("/v1/admin/model-settings")
    assert saved.status_code == 200
    assert saved.json()["data"]["modelId"] == "router/openai/gpt-4o"
    assert listed.json()["data"][0]["hidden"] is True
    assert await llm_providers.hidden_model_ids(db, test_org.id) == {"router/openai/gpt-4o"}


async def test_out_of_range_parameters_are_rejected(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user)) as client:
        too_hot = await client.put("/v1/admin/model-settings/m", json={"temperature": 3})
    assert too_hot.status_code == 422


async def test_only_an_administrator_manages_providers(
    db: AsyncSession, test_org: Organization, test_user: User
) -> None:
    async with _client(_app(db, test_org, test_user, role="member")) as client:
        responses = [
            await client.get("/v1/admin/llm-providers"),
            await client.post("/v1/admin/llm-providers", json=BODY),
            await client.put("/v1/admin/model-settings/m", json={"hidden": True}),
        ]
    assert [r.status_code for r in responses] == [403, 403, 403]
