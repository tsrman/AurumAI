from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import get_current_user, UserInfo
from src.core.config import settings
from src.core.dependencies import get_org_db_session
from src.schemas.common import ApiResponse, Meta
from src.services.llm_providers import list_providers, organization_catalog
from src.services.model_access import allowed_model_ids
from src.services.model_catalog import GatewayCatalogSnapshot, GatewayCatalogStatus
from src.services.organization_model_settings import organization_model_settings_service
# Re-exported: the marker list and this predicate moved to the shared catalog
# so services on the authorization path can filter to chat models without
# importing a router.
from src.services.model_catalog import is_chat_model as is_chat_model

router = APIRouter()

# Catalog bookkeeping that people's pickers do not get.
_INTERNAL_KEYS = ("provider", "display_name", "hidden")


def _meta() -> Meta:
    return Meta(requestId="req_", timestamp=datetime.now(timezone.utc).isoformat())


def _mock_models() -> list[dict[str, Any]]:
    return [
        {"id": "gpt-4o-mini", "object": "model"},
        {"id": "gpt-4o", "object": "model"},
        {"id": "claude-3-5-sonnet", "object": "model"},
    ]


async def list_gateway_models() -> list[dict[str, Any]]:
    """Return chat-capable models from the configured LLM gateway."""
    if settings.DEBUG and not settings.GATEWAY_API_KEY:
        return _mock_models()
    if not settings.gateway_configured:
        # No gateway in the environment: providers added in the Admin GUI are the source.
        return []

    try:
        async with httpx.AsyncClient(
            timeout=30.0, verify=settings.gateway_verify
        ) as client:
            response = await client.get(
                f"{settings.LLM_GATEWAY_URL}/v1/models",
                headers={
                    "Authorization": f"Bearer {settings.GATEWAY_API_KEY}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            payload = response.json()
    except Exception:
        return _mock_models()

    models = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(models, list):
        models = []
    return [
        m
        for m in models
        if not isinstance(m, dict) or is_chat_model(str(m.get("id") or ""))
    ]


async def _default_snapshot(*, has_providers: bool) -> GatewayCatalogSnapshot:
    """The environment's gateway as models; an unreachable one lists nothing."""
    if has_providers and not settings.gateway_configured:
        # The development mock stands in for a missing gateway only while nothing real is added.
        return GatewayCatalogSnapshot(GatewayCatalogStatus.AVAILABLE, ())
    models = await list_gateway_models()
    return GatewayCatalogSnapshot(GatewayCatalogStatus.AVAILABLE, tuple(models))


@router.get("/models")
async def list_models(
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[dict[str, Any]]]:
    """Return the organization's models readable through Authorization v2 grants."""
    org_uuid = UUID(user.org_id)
    has_providers = any(p.enabled for p in await list_providers(session, org_uuid))
    catalog = await organization_catalog(
        session, org_uuid, default_snapshot=await _default_snapshot(has_providers=has_providers)
    )
    models = [dict(m) for m in catalog.snapshot.models if isinstance(m, dict)]
    model_ids = {m.get("id") for m in models if isinstance(m, dict)}
    visible_ids = set(
        await allowed_model_ids(
            session,
            user.org_id,
            [i for i in model_ids if isinstance(i, str) and i],
            user_id=user.user_id,
            role=user.role,
        )
    )
    vision_ids: set[str] = set()
    if settings.IMAGES_ENABLED and user.org_id:
        vision_ids = set(
            await organization_model_settings_service.vision_models(session, UUID(user.org_id))
        )
    # `vision` tells the composer whether this model may receive images.
    models = [
        {
            **{k: v for k, v in m.items() if k not in _INTERNAL_KEYS},
            "vision": m["id"] in vision_ids,
            **({"displayName": m["display_name"]} if m.get("display_name") else {}),
        }
        for m in models
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"] in visible_ids
    ]
    return ApiResponse(data=models, meta=_meta())
