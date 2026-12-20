"""LLM providers and the settings of models, managed by an organization administrator."""

import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import require_org_admin
from src.core.dependencies import get_current_org_id, get_org_db_session
from src.models.llm_provider import LlmModelSetting, LlmProvider
from src.schemas.admin_llm_providers import (
    ModelSettingsResponse,
    ModelSettingsUpdate,
    ProviderCheckResponse,
    ProviderCreate,
    ProviderResponse,
    ProviderUpdate,
)
from src.schemas.common import ApiResponse, Meta
from src.services import llm_providers as providers

router = APIRouter()

_ERRORS = {
    "provider_not_found": status.HTTP_404_NOT_FOUND,
    "provider_slug_taken": status.HTTP_409_CONFLICT,
    "provider_url_refused": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "provider_key_unreadable": status.HTTP_409_CONFLICT,
}


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


def _fail(exc: providers.ProviderError) -> HTTPException:
    detail = {"code": exc.code, **({"reason": exc.reason} if exc.reason else {})}
    return HTTPException(_ERRORS.get(exc.code, status.HTTP_422_UNPROCESSABLE_CONTENT), detail=detail)


def _view(provider: LlmProvider) -> ProviderResponse:
    return ProviderResponse(
        id=provider.id,
        slug=provider.slug,
        name=provider.name,
        base_url=provider.base_url,
        has_api_key=bool(provider.api_key_sealed),
        enabled=provider.enabled,
        created_at=provider.created_at,
    )


def _settings_view(row: LlmModelSetting) -> ModelSettingsResponse:
    return ModelSettingsResponse(
        model_id=row.model_id,
        display_name=row.display_name,
        temperature=row.temperature,
        top_p=row.top_p,
        max_tokens=row.max_tokens,
        reasoning_effort=row.reasoning_effort,
        system_prompt=row.system_prompt,
        hidden=row.hidden,
    )


@router.get("/llm-providers", response_model=ApiResponse[list[ProviderResponse]])
async def list_llm_providers(
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ProviderResponse]]:
    rows = await providers.list_providers(session, org_id)
    return ApiResponse(data=[_view(row) for row in rows], meta=_meta())


@router.post(
    "/llm-providers",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResponse[ProviderResponse],
)
async def create_llm_provider(
    data: ProviderCreate,
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ProviderResponse]:
    try:
        provider = await providers.create_provider(
            session, org_id, slug=data.slug, name=data.name, base_url=data.base_url, api_key=data.api_key
        )
    except providers.ProviderError as exc:
        raise _fail(exc) from None
    await session.commit()
    return ApiResponse(data=_view(provider), meta=_meta())


@router.patch("/llm-providers/{provider_id}", response_model=ApiResponse[ProviderResponse])
async def update_llm_provider(
    provider_id: UUID,
    data: ProviderUpdate,
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ProviderResponse]:
    changes: dict[str, object] = {}
    if "api_key" in data.model_fields_set:
        changes["api_key"] = data.api_key
    try:
        provider = await providers.update_provider(
            session,
            org_id,
            provider_id,
            name=data.name,
            base_url=data.base_url,
            enabled=data.enabled,
            **changes,  # type: ignore[arg-type]
        )
    except providers.ProviderError as exc:
        raise _fail(exc) from None
    await session.commit()
    return ApiResponse(data=_view(provider), meta=_meta())


@router.delete("/llm-providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_provider(
    provider_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await providers.delete_provider(session, org_id, provider_id)
    except providers.ProviderError as exc:
        raise _fail(exc) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/llm-providers/{provider_id}/check", response_model=ApiResponse[ProviderCheckResponse])
async def check_llm_provider(
    provider_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ProviderCheckResponse]:
    """Whether the provider answers with a model list now."""
    try:
        provider = await providers.get_provider(session, org_id, provider_id)
        # Release the transaction before the outbound call.
        await session.commit()
        listed = await providers.provider_models(provider)
    except providers.ProviderError as exc:
        raise _fail(exc) from None
    except Exception:
        return ApiResponse(data=ProviderCheckResponse(status="unavailable", models=0), meta=_meta())
    return ApiResponse(data=ProviderCheckResponse(status="available", models=len(listed)), meta=_meta())


@router.get("/model-settings", response_model=ApiResponse[list[ModelSettingsResponse]])
async def list_model_settings(
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ModelSettingsResponse]]:
    rows = await providers.model_settings(session, org_id)
    return ApiResponse(data=[_settings_view(row) for row in rows.values()], meta=_meta())


@router.put("/model-settings/{model_id:path}", response_model=ApiResponse[ModelSettingsResponse])
async def update_model_settings(
    model_id: str,
    data: ModelSettingsUpdate,
    user: UserInfo = Depends(require_org_admin),
    org_id: UUID = Depends(get_current_org_id),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ModelSettingsResponse]:
    if not model_id or len(model_id) > 255:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "model_id_invalid"})
    changes = {key: getattr(data, key) for key in data.model_fields_set}
    if changes.get("hidden") is None:
        changes.pop("hidden", None)
    row = await providers.update_model_settings(session, org_id, model_id, **changes)
    await session.commit()
    return ApiResponse(data=_settings_view(row), meta=_meta())
