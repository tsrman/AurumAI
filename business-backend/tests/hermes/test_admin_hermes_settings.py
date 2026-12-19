"""Admins choose the organization's Hermes egress mode within the operator maximum
and the model Hermes runs on among the models the organization grants."""

import httpx
from fastapi import FastAPI
from httpx import ASGITransport

from src.core.auth import UserInfo
from src.core.authorization_dependencies import require_org_admin
from src.core.config import settings
from src.core.dependencies import get_current_org_id, get_org_db_session
from src.middleware.error_handler import setup_exception_handlers
from src.routers import admin_hermes


def _app(db, org_id) -> FastAPI:  # noqa: ANN001
    app = FastAPI()
    setup_exception_handlers(app)
    app.include_router(admin_hermes.router, prefix="/v1/admin")

    async def session():  # noqa: ANN202
        yield db

    app.dependency_overrides[require_org_admin] = lambda: UserInfo(user_id="u", org_id=str(org_id), role="org_admin")
    app.dependency_overrides[get_current_org_id] = lambda: org_id
    app.dependency_overrides[get_org_db_session] = session
    return app


async def test_default_mode_and_bounded_updates(db, test_org, monkeypatch) -> None:
    monkeypatch.setattr(settings, "HERMES_EGRESS_MAX_MODE", "packages")
    async with httpx.AsyncClient(transport=ASGITransport(app=_app(db, test_org.id)), base_url="http://t") as client:
        initial = (await client.get("/v1/admin/settings/hermes")).json()["data"]
        above = await client.put("/v1/admin/settings/hermes", json={"egressMode": "public"})
        lowered = (await client.put("/v1/admin/settings/hermes", json={"egressMode": "none"})).json()["data"]
        unknown = await client.put("/v1/admin/settings/hermes", json={"egressMode": "everything"})

    assert initial == {
        "enabled": False,
        "egressMode": "packages",
        "egressMaxMode": "packages",
        "model": None,
        "sandboxVariant": None,
        "sandboxVariants": ["standard"],
    }
    assert above.status_code == 422
    assert lowered["egressMode"] == "none"
    assert unknown.status_code == 400


async def test_the_model_must_be_granted_and_can_be_cleared(db, test_org, monkeypatch) -> None:
    from fastapi import HTTPException

    checked: list[str] = []

    async def allowed(session, org_id, model, **_):  # noqa: ANN001, ANN003, ANN202
        checked.append(model)
        if model != "granted-model":
            raise HTTPException(status_code=403, detail="Model not allowed")

    monkeypatch.setattr(admin_hermes, "ensure_model_allowed", allowed)
    async with httpx.AsyncClient(transport=ASGITransport(app=_app(db, test_org.id)), base_url="http://t") as client:
        refused = await client.put("/v1/admin/settings/hermes", json={"model": "other"})
        chosen = (await client.put("/v1/admin/settings/hermes", json={"model": "granted-model"})).json()["data"]
        mode_only = (await client.put("/v1/admin/settings/hermes", json={"egressMode": "none"})).json()["data"]
        cleared = (await client.put("/v1/admin/settings/hermes", json={"model": None})).json()["data"]

    assert refused.status_code == 403
    assert chosen["model"] == "granted-model"
    assert mode_only["model"] == "granted-model" and mode_only["egressMode"] == "none"
    assert cleared["model"] is None
    assert checked == ["other", "granted-model"]


async def test_a_model_is_checked_for_native_tool_calls(db, test_org, monkeypatch) -> None:
    from fastapi import HTTPException

    from src.services import hermes_model_probe

    async def allowed(session, org_id, model, **_):  # noqa: ANN001, ANN003, ANN202
        if model == "not-granted":
            raise HTTPException(status_code=403, detail="Model not allowed")

    def scripted(chunks):  # noqa: ANN001, ANN202
        async def stream_chat(request, **_):  # noqa: ANN001, ANN003, ANN202
            assert request["tool_choice"]["function"]["name"] == "ping"
            if isinstance(chunks, Exception):
                raise chunks
            for chunk in chunks:
                yield chunk

        return stream_chat

    monkeypatch.setattr(admin_hermes, "ensure_model_allowed", allowed)
    call = '{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"ping"}}]}}]}'
    text = '{"choices":[{"delta":{"content":"ping"}}]}'

    async def check(model: str, chunks) -> httpx.Response:  # noqa: ANN001
        monkeypatch.setattr(hermes_model_probe.llm_client, "stream_chat", scripted(chunks))
        async with httpx.AsyncClient(transport=ASGITransport(app=_app(db, test_org.id)), base_url="http://t") as client:
            return await client.post("/v1/admin/settings/hermes/model-check", json={"model": model})

    with_calls = await check("good", [text, call])
    without = await check("plain", [text])
    unreachable = await check("down", RuntimeError("402"))
    refused = await check("not-granted", [call])

    assert with_calls.json()["data"] == {"model": "good", "toolCalls": True}
    assert without.json()["data"]["toolCalls"] is False
    assert unreachable.json()["data"]["toolCalls"] is None
    assert refused.status_code == 403


async def test_the_sandbox_variant_is_chosen_among_those_the_operator_offers(db, test_org, monkeypatch) -> None:
    monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "standard")
    async with httpx.AsyncClient(transport=ASGITransport(app=_app(db, test_org.id)), base_url="http://t") as client:
        refused = await client.put("/v1/admin/settings/hermes", json={"sandboxVariant": "minimal"})
        monkeypatch.setattr(settings, "HERMES_SANDBOX_VARIANTS", "standard,minimal")
        offered = (await client.get("/v1/admin/settings/hermes")).json()["data"]
        chosen = (await client.put("/v1/admin/settings/hermes", json={"sandboxVariant": "minimal"})).json()["data"]
        kept = (await client.put("/v1/admin/settings/hermes", json={"egressMode": "none"})).json()["data"]
        cleared = (await client.put("/v1/admin/settings/hermes", json={"sandboxVariant": None})).json()["data"]
        unknown = await client.put("/v1/admin/settings/hermes", json={"sandboxVariant": "privileged"})

    assert refused.status_code == 422
    assert offered["sandboxVariants"] == ["minimal", "standard"] and offered["sandboxVariant"] is None
    assert chosen["sandboxVariant"] == "minimal"
    assert kept["sandboxVariant"] == "minimal"  # a field left out is kept
    assert cleared["sandboxVariant"] is None
    assert unknown.status_code == 400
